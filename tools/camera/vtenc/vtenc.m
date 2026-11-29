/*
 * vtenc - encode synthetic frames through VTCompressionSession with iOS's own software encoders, for bluesh run:
 *
 *   vtenc CODEC [W H [FRAMES [OUT.mp4]]]     CODEC: avc1 (H.264) or hvc1 (HEVC); default 1280 720 60
 *
 * iOS 16.7 ships software encoders for both but registers neither (VideoToolbox lists only the iPhone's AVE
 * hardware encoders; VCPAVCRegisterEncoder and VCPHEVCRegisterEncoder are empty): H264VideoEncoder_CreateInstance
 * (VideoProcessing.framework, exported) and HEVCVideoEncoder_CreateInstance (VCPHEVC.videocodec, exported). vtenc
 * registers them with VTRegisterVideoEncoderWithInfo as bluecam does in mediaserverd, encodes a moving gradient
 * (NV12), and prints the session status, whether VideoToolbox reports a hardware encoder, frames out, bytes and fps.
 * With OUT it writes the stream to an MP4 (AVAssetWriter passthrough), e.g. to decode it again with vtdec.
 *
 * Copyright (c) 2026 pixel3-ios. MIT licence.
 */
#import <AVFoundation/AVFoundation.h>
#import <VideoToolbox/VideoToolbox.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <mach/mach_time.h>

static unsigned frames;
static size_t bytes;
static OSStatus firstErr;
static CMFormatDescriptionRef fmt;
static NSMutableArray *samples;	/* kept for OUT, written after the last frame */

static double now(void)
{
	static mach_timebase_info_data_t tb;
	if (tb.denom == 0) mach_timebase_info(&tb);
	return (double)mach_absolute_time() * tb.numer / tb.denom / 1e9;
}

/* Register one of iOS's unregistered software encoders (see the header). 0 if registered. */
static int registerEncoder(uint32_t codec)
{
	const char *lib = codec == 'avc1' ? "/System/Library/PrivateFrameworks/VideoProcessing.framework/VideoProcessing"
	    : "/System/Library/VideoCodecs/VCPHEVC.videocodec";
	const char *sym = codec == 'avc1' ? "H264VideoEncoder_CreateInstance" : "HEVCVideoEncoder_CreateInstance";
	void *h = dlopen(lib, RTLD_NOW | RTLD_LOCAL);
	void *create = h ? dlsym(h, sym) : NULL;
	void *vt = dlopen("/System/Library/Frameworks/VideoToolbox.framework/VideoToolbox", RTLD_NOW | RTLD_GLOBAL);
	int (*reg)(uint32_t, CFDictionaryRef, void *) = vt ? dlsym(vt, "VTRegisterVideoEncoderWithInfo") : NULL;
	CFStringRef *idKey = vt ? dlsym(vt, "kVTVideoEncoderList_EncoderID") : NULL;
	CFStringRef *nameKey = vt ? dlsym(vt, "kVTVideoEncoderList_EncoderName") : NULL;
	CFStringRef *hwKey = vt ? dlsym(vt, "kVTVideoEncoderList_IsHardwareAccelerated") : NULL;
	if (!create || !reg || !idKey || !nameKey || !hwKey) {
		printf("vtenc: %s not found (lib %p, create %p, register %p)\n", sym, h, create, reg);
		return -1;
	}
	const void *keys[] = { *idKey, *nameKey, *hwKey };
	const void *values[] = {
		codec == 'avc1' ? CFSTR("com.apple.videotoolbox.videoencoder.h264.sw") : CFSTR("com.apple.videotoolbox.videoencoder.hevc.vcp"),
		codec == 'avc1' ? CFSTR("H.264 (VideoProcessing, software)") : CFSTR("HEVC (VCPHEVC, software)"),
		kCFBooleanFalse };
	CFDictionaryRef info = CFDictionaryCreate(NULL, keys, values, 3, &kCFTypeDictionaryKeyCallBacks,
	    &kCFTypeDictionaryValueCallBacks);
	int st = reg(codec, info, create);
	CFRelease(info);
	printf("vtenc: registered %s: %d\n", sym, st);
	return st;
}

static void out(void *ref, void *frameRef, OSStatus st, VTEncodeInfoFlags flags, CMSampleBufferRef sb)
{
	if (st != noErr || sb == NULL) {
		if (firstErr == noErr) firstErr = st ? st : -1;
		return;
	}
	frames++;
	bytes += CMSampleBufferGetTotalSampleSize(sb);
	if (fmt == NULL) fmt = (CMFormatDescriptionRef)CFRetain(CMSampleBufferGetFormatDescription(sb));
	if (samples) {
		@synchronized (samples) { [samples addObject:(__bridge id)sb]; }
	}
}

static void fill(CVPixelBufferRef pb, int w, int h, int n)
{
	CVPixelBufferLockBaseAddress(pb, 0);
	uint8_t *y = CVPixelBufferGetBaseAddressOfPlane(pb, 0);
	size_t yr = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);
	for (int j = 0; j < h; j++)
		for (int i = 0; i < w; i++) y[j * yr + i] = (uint8_t)(i + j + 4 * n);
	uint8_t *c = CVPixelBufferGetBaseAddressOfPlane(pb, 1);
	size_t cr = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);
	for (int j = 0; j < h / 2; j++)
		for (int i = 0; i < w / 2; i++) { c[j * cr + 2 * i] = (uint8_t)(128 + j - n); c[j * cr + 2 * i + 1] = (uint8_t)(i + n); }
	CVPixelBufferUnlockBaseAddress(pb, 0);
}

int main(int argc, char **argv)
{
	@autoreleasepool {
		if (argc < 2 || (strcmp(argv[1], "avc1") && strcmp(argv[1], "hvc1"))) {
			fprintf(stderr, "usage: vtenc avc1|hvc1 [W H [FRAMES [OUT.mp4]]]\n");
			return 2;
		}
		uint32_t codec = argv[1][0] == 'a' ? 'avc1' : 'hvc1';
		int w = argc > 3 ? atoi(argv[2]) : 1280, h = argc > 3 ? atoi(argv[3]) : 720;
		int n = argc > 4 ? atoi(argv[4]) : 60;
		const char *path = argc > 5 ? argv[5] : NULL;
		registerEncoder(codec);

		VTCompressionSessionRef s = NULL;
		NSDictionary *src = @{ (id)kCVPixelBufferPixelFormatTypeKey: @(kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange),
			(id)kCVPixelBufferWidthKey: @(w), (id)kCVPixelBufferHeightKey: @(h),
			(id)kCVPixelBufferIOSurfacePropertiesKey: @{} };
		OSStatus st = VTCompressionSessionCreate(NULL, w, h, codec, NULL, (__bridge CFDictionaryRef)src, NULL, out, NULL, &s);
		printf("vtenc: %s %dx%d: VTCompressionSessionCreate %d\n", argv[1], w, h, (int)st);
		if (st) return 1;
		CFBooleanRef hw = NULL;
		VTSessionCopyProperty(s, kVTCompressionPropertyKey_UsingHardwareAcceleratedVideoEncoder, NULL, &hw);
		CFStringRef enc = NULL;
		VTSessionCopyProperty(s, CFSTR("EncoderID"), NULL, &enc);
		VTSessionSetProperty(s, kVTCompressionPropertyKey_RealTime, kCFBooleanTrue);
		VTSessionSetProperty(s, kVTCompressionPropertyKey_ExpectedFrameRate, (__bridge CFNumberRef)@30);
		VTSessionSetProperty(s, kVTCompressionPropertyKey_AverageBitRate, (__bridge CFNumberRef)@(w * h * 4));
		VTCompressionSessionPrepareToEncodeFrames(s);

		if (path) samples = [NSMutableArray array];

		CVPixelBufferPoolRef pool = VTCompressionSessionGetPixelBufferPool(s);
		double t0 = now();
		for (int i = 0; i < n; i++) {
			CVPixelBufferRef pb = NULL;
			if (pool) CVPixelBufferPoolCreatePixelBuffer(NULL, pool, &pb);
			else CVPixelBufferCreate(NULL, w, h, kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange, (__bridge CFDictionaryRef)src, &pb);
			fill(pb, w, h, i);
			st = VTCompressionSessionEncodeFrame(s, pb, CMTimeMake(i, 30), CMTimeMake(1, 30), NULL, NULL, NULL);
			CVPixelBufferRelease(pb);
			if (st) { printf("vtenc: frame %d: VTCompressionSessionEncodeFrame %d\n", i, (int)st); break; }
		}
		VTCompressionSessionCompleteFrames(s, kCMTimeInvalid);
		double dt = now() - t0;
		printf("vtenc: %s encoder %s, hardware %s: %u of %d frames, %zu bytes, %.1f fps, first error %d\n", argv[1],
		    enc ? CFStringGetCStringPtr(enc, kCFStringEncodingUTF8) : "?", hw == kCFBooleanTrue ? "yes" : "no", frames, n,
		    bytes, dt > 0 ? frames / dt : 0, (int)firstErr);
		VTCompressionSessionInvalidate(s);
		if (path && fmt && samples.count) {
			NSURL *url = [NSURL fileURLWithPath:@(path)];
			[[NSFileManager defaultManager] removeItemAtURL:url error:nil];
			AVAssetWriter *writer = [AVAssetWriter assetWriterWithURL:url fileType:AVFileTypeMPEG4 error:nil];
			AVAssetWriterInput *input = [AVAssetWriterInput assetWriterInputWithMediaType:AVMediaTypeVideo
			    outputSettings:nil sourceFormatHint:fmt];
			[writer addInput:input];
			[writer startWriting];
			[writer startSessionAtSourceTime:CMSampleBufferGetPresentationTimeStamp((__bridge CMSampleBufferRef)samples[0])];
			for (id sb in samples) {
				while (!input.readyForMoreMediaData) usleep(1000);
				[input appendSampleBuffer:(__bridge CMSampleBufferRef)sb];
			}
			[input markAsFinished];
			dispatch_semaphore_t done = dispatch_semaphore_create(0);
			[writer finishWritingWithCompletionHandler:^{ dispatch_semaphore_signal(done); }];
			dispatch_semaphore_wait(done, DISPATCH_TIME_FOREVER);
			printf("vtenc: wrote %s: status %ld %s\n", path, (long)writer.status, writer.error ? writer.error.description.UTF8String : "");
		}
		return frames > 0 && firstErr == noErr ? 0 : 1;
	}
}
