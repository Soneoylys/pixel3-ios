/*
 * vtdec - decode a video file's first video track through VTDecompressionSession, for bluesh run:
 *
 *   vtdec FILE [MAXFRAMES [a]]     a: asynchronous decompression (frames in flight on the decoder's threads)
 *
 * Reads compressed samples with AVAssetReader (no output settings), decodes each into NV12, and prints
 * the codec, size, VTDecompressionSessionCreate's status, whether VideoToolbox reports a hardware decoder
 * (kVTDecompressionPropertyKey_UsingHardwareAcceleratedVideoDecoder), frames decoded, errors and fps.
 *
 * Copyright (c) 2026 pixel3-ios. MIT licence.
 */
#import <AVFoundation/AVFoundation.h>
#import <VideoToolbox/VideoToolbox.h>
#include <stdio.h>
#include <stdlib.h>
#include <mach/mach_time.h>

static int decoded, failed;
static OSStatus firstErr;

static void out(void *ref, void *frameRef, OSStatus st, VTDecodeInfoFlags flags, CVImageBufferRef img,
		CMTime pts, CMTime dur)
{
	if (st == noErr && img) decoded++;
	else { if (!failed) firstErr = st; failed++; }
}

static double now(void)
{
	static mach_timebase_info_data_t tb;
	if (!tb.denom) mach_timebase_info(&tb);
	return (double)mach_absolute_time() * tb.numer / tb.denom / 1e9;
}

int main(int argc, char **argv)
{
	@autoreleasepool {
		if (argc < 2) { fprintf(stderr, "usage: vtdec FILE [MAXFRAMES [a]]\n"); return 2; }
		int maxf = argc > 2 ? atoi(argv[2]) : 0;
		VTDecodeFrameFlags dflags = argc > 3 && argv[3][0] == 'a' ? kVTDecodeFrame_EnableAsynchronousDecompression : 0;
		AVURLAsset *asset = [AVURLAsset URLAssetWithURL:[NSURL fileURLWithPath:@(argv[1])] options:nil];
		AVAssetTrack *track = [asset tracksWithMediaType:AVMediaTypeVideo].firstObject;
		if (!track) { printf("vtdec: no video track\n"); return 1; }
		CMVideoFormatDescriptionRef fd = (__bridge CMVideoFormatDescriptionRef)track.formatDescriptions.firstObject;
		FourCharCode c = CMFormatDescriptionGetMediaSubType(fd);
		CMVideoDimensions d = CMVideoFormatDescriptionGetDimensions(fd);
		printf("vtdec: %s: '%c%c%c%c' %dx%d, %.1f fps nominal\n", argv[1], c >> 24, (c >> 16) & 255,
		       (c >> 8) & 255, c & 255, d.width, d.height, track.nominalFrameRate);

		NSDictionary *attrs = @{(id)kCVPixelBufferPixelFormatTypeKey: @(kCVPixelFormatType_420YpCbCr8BiPlanarFullRange),
					(id)kCVPixelBufferIOSurfacePropertiesKey: @{}};
		VTDecompressionOutputCallbackRecord cb = {out, NULL};
		VTDecompressionSessionRef s = NULL;
		double t0 = now();
		OSStatus st = VTDecompressionSessionCreate(NULL, fd, NULL, (__bridge CFDictionaryRef)attrs, &cb, &s);
		printf("vtdec: session create %d (%.1f ms)\n", (int)st, (now() - t0) * 1e3);
		if (st != noErr) return 1;
		CFBooleanRef hw = NULL;
		st = VTSessionCopyProperty(s, kVTDecompressionPropertyKey_UsingHardwareAcceleratedVideoDecoder, NULL, &hw);
		printf("vtdec: hardware decoder: %s (status %d)\n", hw ? (CFBooleanGetValue(hw) ? "yes" : "no") : "?", (int)st);
		if (hw) CFRelease(hw);

		NSError *err = nil;
		AVAssetReader *r = [AVAssetReader assetReaderWithAsset:asset error:&err];
		AVAssetReaderTrackOutput *o = [AVAssetReaderTrackOutput assetReaderTrackOutputWithTrack:track outputSettings:nil];
		[r addOutput:o];
		if (![r startReading]) { printf("vtdec: reader: %s\n", err.description.UTF8String); return 1; }
		int n = 0;
		t0 = now();
		CMSampleBufferRef sb;
		while ((sb = [o copyNextSampleBuffer])) {
			if (CMSampleBufferGetNumSamples(sb) > 0) {
				VTDecodeInfoFlags f = 0;
				OSStatus ds = VTDecompressionSessionDecodeFrame(s, sb, dflags, NULL, &f);
				if (ds != noErr) { if (!failed) firstErr = ds; failed++; }
				n++;
			}
			CFRelease(sb);
			if (maxf && n >= maxf) break;
		}
		VTDecompressionSessionWaitForAsynchronousFrames(s);
		double t = now() - t0;
		printf("vtdec: %s, %d samples, %d decoded, %d failed (first error %d), %.2f s, %.1f fps\n", dflags ? "async" : "sync", n, decoded, failed,
		       (int)firstErr, t, t > 0 ? decoded / t : 0);
		VTDecompressionSessionInvalidate(s);
		CFRelease(s);
		return decoded > 0 && !failed ? 0 : 1;
	}
}
