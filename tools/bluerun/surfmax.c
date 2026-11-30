/*
 * surfmax: print IOSurfaceGetPropertyMaximum / GetPropertyAlignment for the main creation keys.
 * BaseBoard's +[IOSurface bs_IOSurfaceWithWidth:height:options:] returns nil without asking the kernel when a
 * size is above the maximum (PosterBoard's home-screen previews, mem55).
 */
#include <CoreFoundation/CoreFoundation.h>
#include <stdio.h>

extern const CFStringRef kIOSurfaceWidth, kIOSurfaceHeight, kIOSurfaceBytesPerRow, kIOSurfaceBytesPerElement, kIOSurfaceAllocSize;
extern size_t IOSurfaceGetPropertyMaximum(CFStringRef property);
extern size_t IOSurfaceGetPropertyAlignment(CFStringRef property);

int
main(void)
{
	const CFStringRef keys[] = { kIOSurfaceWidth, kIOSurfaceHeight, kIOSurfaceBytesPerRow, kIOSurfaceBytesPerElement, kIOSurfaceAllocSize };
	for (unsigned i = 0; i < sizeof(keys) / sizeof(keys[0]); i++) {
		char name[64];
		CFStringGetCString(keys[i], name, sizeof(name), kCFStringEncodingUTF8);
		printf("%-24s max %zu align %zu\n", name, IOSurfaceGetPropertyMaximum(keys[i]), IOSurfaceGetPropertyAlignment(keys[i]));
	}
	return 0;
}
