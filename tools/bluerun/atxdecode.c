/*
 * atxdecode: decode an image file (e.g. a PosterBoard ASTC .atx snapshot) with ImageIO, draw it into a BGRA bitmap
 * with CoreGraphics and print its size and mean colour. Checks the CPU decode path PosterBoard's previews use.
 * tools/bluesh.py run /usr/local/bin/atxdecode FILE   (%20 in FILE stands for a space)
 */
#include <CoreFoundation/CoreFoundation.h>
#include <CoreGraphics/CoreGraphics.h>
#include <ImageIO/ImageIO.h>
#include <stdio.h>
#include <stdlib.h>

int
main(int argc, char **argv)
{
	if (argc != 2) {
		fprintf(stderr, "usage: atxdecode FILE\n");
		return 2;
	}
	for (char *s = argv[1], *o = argv[1];; s++, o++) {
		if (s[0] == '%' && s[1] == '2' && s[2] == '0') {
			*o = ' ';
			s += 2;
		} else if ((*o = *s) == '\0') {
			break;
		}
	}
	CFURLRef url = CFURLCreateFromFileSystemRepresentation(NULL, (const UInt8 *)argv[1], (CFIndex)strlen(argv[1]), false);
	CGImageSourceRef src = CGImageSourceCreateWithURL(url, NULL);
	if (src == NULL) {
		printf("no source\n");
		return 1;
	}
	CFStringRef type = CGImageSourceGetType(src);
	char t[128] = "?";
	if (type != NULL) {
		CFStringGetCString(type, t, sizeof(t), kCFStringEncodingUTF8);
	}
	CGImageRef image = CGImageSourceCreateImageAtIndex(src, 0, NULL);
	printf("type %s, %zu images, image %p\n", t, CGImageSourceGetCount(src), (void *)image);
	if (image == NULL) {
		return 1;
	}
	size_t w = CGImageGetWidth(image), h = CGImageGetHeight(image);
	printf("%zux%zu bpc %zu bpp %zu bpr %zu alpha %d\n", w, h, CGImageGetBitsPerComponent(image), CGImageGetBitsPerPixel(image),
	    CGImageGetBytesPerRow(image), CGImageGetAlphaInfo(image));
	uint8_t *px = calloc(w * h, 4);
	CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
	CGContextRef ctx = CGBitmapContextCreate(px, w, h, 8, w * 4, cs, kCGImageAlphaPremultipliedFirst | kCGBitmapByteOrder32Little);
	CGContextDrawImage(ctx, CGRectMake(0, 0, w, h), image);
	double sum[4] = { 0 };
	for (size_t i = 0; i < w * h; i++) {
		for (int c = 0; c < 4; c++) {
			sum[c] += px[i * 4 + c];
		}
	}
	printf("mean B %.1f G %.1f R %.1f A %.1f; top-left %02x%02x%02x%02x\n", sum[0] / (w * h), sum[1] / (w * h), sum[2] / (w * h),
	    sum[3] / (w * h), px[3], px[2], px[1], px[0]);
	return 0;
}
