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
 * Settings to try, after the codec: avc1,noreorder,fast,baseline,nort,gop=N (no B-frames; speed over quality and
 * quality 0.25; H.264 baseline profile; real time off; keyframe interval), inproc (VTApplyRestrictions bit 4:
 * run the encoder in vtenc's process instead of mediaserverd's com.apple.coremedia.compressionsession), noise (add
 * luma noise to each frame), pace (submit at 30 fps wall time), br=N (average bit rate, default 4 bits per pixel).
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
#include <sys/resource.h>
#include <pthread.h>
#include <mach/mach.h>

/* ',sample': every 0.5 s, each other thread's run state and the function its PC (and LR) is in. */
static void *sampler(void *arg)
{
	mach_port_t self = mach_thread_self();
	for (int round = 0; round < 6; round++) {
		usleep(500000);
		thread_act_array_t th;
		mach_msg_type_number_t n;
		if (task_threads(mach_task_self(), &th, &n) != KERN_SUCCESS) return NULL;
		for (mach_msg_type_number_t i = 0; i < n; i++) {
			if (th[i] == self) continue;
			struct thread_basic_info bi;
			mach_msg_type_number_t bc = THREAD_BASIC_INFO_COUNT;
			thread_info(th[i], THREAD_BASIC_INFO, (thread_info_t)&bi, &bc);
			arm_thread_state64_t st;
			mach_msg_type_number_t sc = ARM_THREAD_STATE64_COUNT;
			const char *pcs = "?", *lrs = "?";
			if (thread_get_state(th[i], ARM_THREAD_STATE64, (thread_state_t)&st, &sc) == KERN_SUCCESS) {
				Dl_info d;
				if (dladdr((void *)arm_thread_state64_get_pc(st), &d) && d.dli_sname) pcs = d.dli_sname;
				if (dladdr((void *)arm_thread_state64_get_lr(st), &d) && d.dli_sname) lrs = d.dli_sname;
			}
			printf("sample %d: thread %u state %d cpu %d/1000: %s <- %s\n", round, i, bi.run_state, bi.cpu_usage, pcs, lrs);
			/* The caller chain (frame pointers): image and offset, as symbols in the shared cache are redacted. */
			uint64_t fp = arm_thread_state64_get_fp(st);
			for (int f = 0; f < 24 && fp && round == 2; f++) {
				uint64_t ret = ((uint64_t *)fp)[1] & 0x0000000fffffffffull;
				Dl_info d;
				if (ret && dladdr((void *)ret, &d)) {
					const char *b = d.dli_fname ? strrchr(d.dli_fname, '/') : NULL;
					printf("  frame %d: %s +0x%llx %s\n", f, b ? b + 1 : "?", ret - (uint64_t)d.dli_fbase,
					    d.dli_sname && strcmp(d.dli_sname, "<redacted>") ? d.dli_sname : "");
				}
				uint64_t next = ((uint64_t *)fp)[0];
				if (next <= fp) break;
				fp = next;
			}
			mach_port_deallocate(mach_task_self(), th[i]);
		}
		vm_deallocate(mach_task_self(), (vm_address_t)th, n * sizeof(*th));
	}
	return NULL;
}

static unsigned frames;
static size_t bytes;
static OSStatus firstErr;
static CMFormatDescriptionRef fmt;
static NSMutableArray *samples;	/* kept for OUT, written after the last frame */

static const char *opts = "";

/* The value after NAME in the CODEC argument's comma list ("" for a bare flag), or NULL. */
static const char *opt(const char *name)
{
	size_t n = strlen(name);
	for (const char *p = opts; (p = strstr(p, name)) != NULL; p += n)
		if (p[-1] == ',' && (p[n] == ',' || p[n] == '=' || p[n] == 0)) return p[n] == '=' ? p + n + 1 : "";
	return NULL;
}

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
	if (opt("v"))
		printf("vtenc: frame %ld: status %d, flags %#x, %s\n", (long)(intptr_t)frameRef, (int)st, (unsigned)flags,
		    sb ? "sample" : "no sample");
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
	if (opt("noise")) {	/* sensor-like noise: FaceTime's H.264 rate control skips frames it judges idle */
		static uint32_t r = 1;
		for (int j = 0; j < h; j++)
			for (int i = 0; i < w; i++) { r = r * 1664525u + 1013904223u; y[j * yr + i] += (uint8_t)((r >> 24) & 15); }
	}
	uint8_t *c = CVPixelBufferGetBaseAddressOfPlane(pb, 1);
	size_t cr = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);
	for (int j = 0; j < h / 2; j++)
		for (int i = 0; i < w / 2; i++) { c[j * cr + 2 * i] = (uint8_t)(128 + j - n); c[j * cr + 2 * i + 1] = (uint8_t)(i + n); }
	CVPixelBufferUnlockBaseAddress(pb, 0);
}

int main(int argc, char **argv)
{
	@autoreleasepool {
		if (argc < 2 || (strncmp(argv[1], "avc1", 4) && strncmp(argv[1], "hvc1", 4))) {
			fprintf(stderr, "usage: vtenc avc1|hvc1[,OPTION...] [W H [FRAMES [OUT.mp4]]]\n");
			return 2;
		}
		uint32_t codec = argv[1][0] == 'a' ? 'avc1' : 'hvc1';
		opts = argv[1];
		int w = argc > 3 ? atoi(argv[2]) : 1280, h = argc > 3 ? atoi(argv[3]) : 720;
		int n = argc > 4 ? atoi(argv[4]) : 60;
		const char *path = argc > 5 ? argv[5] : NULL;
		if (opt("inproc")) {
			/* Must run before the encoder registry exists (registerEncoder creates it). */
			void (*apply)(uint32_t) = (void (*)(uint32_t))dlsym(RTLD_DEFAULT, "VTApplyRestrictions");
			if (apply) apply(1u << 4);
			printf("inproc: VTApplyRestrictions %s\n", apply ? "called" : "missing");
		}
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
		if (opt("props")) {
			CFDictionaryRef sup = NULL;
			VTSessionCopySupportedPropertyDictionary(s, &sup);
			for (NSString *k in [[(__bridge NSDictionary *)sup allKeys] sortedArrayUsingSelector:@selector(compare:)])
				printf("vtenc: property %s\n", k.UTF8String);
			if (sup) CFRelease(sup);
		}
		VTSessionSetProperty(s, kVTCompressionPropertyKey_RealTime, opt("nort") ? kCFBooleanFalse : kCFBooleanTrue);
		if (opt("noreorder"))
			printf("vtenc: no reordering: %d\n", (int)VTSessionSetProperty(s, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse));
		if (opt("fast")) {
			printf("vtenc: speed over quality: %d, quality: %d\n",
			    (int)VTSessionSetProperty(s, CFSTR("PrioritizeEncodingSpeedOverQuality"), kCFBooleanTrue),
			    (int)VTSessionSetProperty(s, kVTCompressionPropertyKey_Quality, (__bridge CFNumberRef)@0.25));
		}
		if (opt("usage"))
			printf("vtenc: usage %d: %d\n", atoi(opt("usage")), (int)VTSessionSetProperty(s, CFSTR("EncoderUsage"), (__bridge CFNumberRef)@(atoi(opt("usage")))));
		if (opt("repeat"))
			printf("vtenc: min repeated frames %d: %d\n", atoi(opt("repeat")), (int)VTSessionSetProperty(s, CFSTR("MinNumRepeatedFramesToEncode"), (__bridge CFNumberRef)@(atoi(opt("repeat")))));
		if (opt("delay"))
			printf("vtenc: max frame delay %d: %d\n", atoi(opt("delay")), (int)VTSessionSetProperty(s, kVTCompressionPropertyKey_MaxFrameDelayCount, (__bridge CFNumberRef)@(atoi(opt("delay")))));
		if (opt("baseline"))
			printf("vtenc: baseline: %d\n", (int)VTSessionSetProperty(s, kVTCompressionPropertyKey_ProfileLevel, kVTProfileLevel_H264_Baseline_AutoLevel));
		if (opt("gop"))
			printf("vtenc: keyframe interval: %d\n", (int)VTSessionSetProperty(s, kVTCompressionPropertyKey_MaxKeyFrameInterval, (__bridge CFNumberRef)@(atoi(opt("gop")))));
		VTSessionSetProperty(s, kVTCompressionPropertyKey_ExpectedFrameRate, (__bridge CFNumberRef)@30);
		int br = opt("br") ? atoi(opt("br")) : w * h * 4;
		printf("vtenc: bit rate %d: %d\n", br, (int)VTSessionSetProperty(s, kVTCompressionPropertyKey_AverageBitRate, (__bridge CFNumberRef)@(br)));
		VTCompressionSessionPrepareToEncodeFrames(s);

		if (path) samples = [NSMutableArray array];

		CVPixelBufferPoolRef pool = VTCompressionSessionGetPixelBufferPool(s);
		if (opt("sample")) {
			pthread_t t;
			pthread_create(&t, NULL, sampler, NULL);
		}
		double t0 = now();
		for (int i = 0; i < n; i++) {
			CVPixelBufferRef pb = NULL;
			if (pool) CVPixelBufferPoolCreatePixelBuffer(NULL, pool, &pb);
			else CVPixelBufferCreate(NULL, w, h, kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange, (__bridge CFDictionaryRef)src, &pb);
			fill(pb, w, h, i);
			if (opt("pace")) {	/* submit at 30 fps wall time, as a camera would */
				double due = t0 + i / 30.0, t = now();
				if (due > t) usleep((useconds_t)((due - t) * 1e6));
			}
			st = VTCompressionSessionEncodeFrame(s, pb, CMTimeMake(i, 30), CMTimeMake(1, 30), NULL, (void *)(intptr_t)i, NULL);
			CVPixelBufferRelease(pb);
			if (st) { printf("vtenc: frame %d: VTCompressionSessionEncodeFrame %d\n", i, (int)st); break; }
		}
		VTCompressionSessionCompleteFrames(s, kCMTimeInvalid);
		double dt = now() - t0;
		struct rusage ru;
		getrusage(RUSAGE_SELF, &ru);
		double cpu = ru.ru_utime.tv_sec + ru.ru_utime.tv_usec / 1e6 + ru.ru_stime.tv_sec + ru.ru_stime.tv_usec / 1e6;
		printf("vtenc: %.2f s wall, %.2f s CPU (%.1f cores busy)\n", dt, cpu, dt > 0 ? cpu / dt : 0);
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
