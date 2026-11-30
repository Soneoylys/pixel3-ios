/*
 * screenprobe.dylib - logs what [UIScreen mainScreen] reports inside a process (DYLD_INSERT_LIBRARIES through
 * sweetenv). PosterBoard sizes its home-screen preview snapshots from mainScreen's _referenceBounds and scale
 * (-[PBFHomeScreenPreviewImageBuilder homeScreenImageForConfiguration:...]); Settings > Wallpaper's previews
 * came out as 0x0 IOSurfaces (mem46). Also hooks that method and +[IOSurface bs_IOSurfaceWithWidth:height:options:]
 * to log imageScale and the callers of zero-size surfaces. Logs at 2 s and every 30 s after, through NSLog ("SCREENPROBE:").
 *
 * Copyright (c) 2026 pixel3-ios. MIT licence.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <CoreGraphics/CGGeometry.h>
#include <dispatch/dispatch.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>

extern void NSLog(CFStringRef format, ...);

static id
send(id target, const char *selector)
{
	return ((id (*)(id, SEL))objc_msgSend)(target, sel_registerName(selector));
}

static CGRect
rect(id target, const char *selector)
{
	if (target == nil || !class_respondsToSelector(object_getClass(target), sel_registerName(selector))) {
		return CGRectMake(-1, -1, -1, -1);
	}
	return ((CGRect (*)(id, SEL))objc_msgSend)(target, sel_registerName(selector));
}

static double
number(id target, const char *selector)
{
	if (target == nil || !class_respondsToSelector(object_getClass(target), sel_registerName(selector))) {
		return -1;
	}
	return ((double (*)(id, SEL))objc_msgSend)(target, sel_registerName(selector));
}


#include <dlfcn.h>
#include <execinfo.h>

typedef void (*home_fn)(id, SEL, id, id, id, double, unsigned long, id);
static home_fn home_orig;
typedef id (*surf_fn)(id, SEL, long, long, id);
static surf_fn surf_orig;

/* -[PBFHomeScreenPreviewImageBuilder homeScreenImageForConfiguration:unlockedPosterSnapshot:screen:imageScaleRelativeToScreen:options:completion:] */
static void
home_hook(id self, SEL cmd, id configuration, id snapshot, id screen, double scale, unsigned long options, id completion)
{
	CGRect r = rect(screen, "_referenceBounds");
	NSLog(CFSTR("SCREENPROBE: homeScreenImage snapshot %p screen %p ref %gx%g scale %g imageScale %g options %lu"), snapshot,
	    screen, r.size.width, r.size.height, number(screen, "scale"), scale, options);
	home_orig(self, cmd, configuration, snapshot, screen, scale, options, completion);
}

/* +[IOSurface(BaseBoard) bs_IOSurfaceWithWidth:height:options:]: log zero sizes with the callers */
static id
surf_hook(id self, SEL cmd, long width, long height, id options)
{
	if (width < 1 || height < 1) {
		void *frames[12];
		int n = backtrace(frames, 12);
		char line[900];
		size_t at = 0;
		for (int i = 1; i < n && at < sizeof(line) - 80; i++) {
			Dl_info info;
			if (dladdr(frames[i], &info) && info.dli_fname != NULL) {	/* image+offset: symbols are redacted */
				const char *base = strrchr(info.dli_fname, '/');
				at += snprintf(line + at, sizeof(line) - at, " | %s+0x%lx", base != NULL ? base + 1 : info.dli_fname,
				    (long)((char *)frames[i] - (char *)info.dli_fbase));
			} else {
				at += snprintf(line + at, sizeof(line) - at, " | %p", frames[i]);
			}
		}
		NSLog(CFSTR("SCREENPROBE: bs_IOSurface %ldx%ld from%s"), width, height, line);
	}
	return surf_orig(self, cmd, width, height, options);
}

static void
install_hooks(void)
{
	Class builder = objc_getClass("PBFHomeScreenPreviewImageBuilder");
	Method m = builder != Nil ? class_getInstanceMethod(builder,
	    sel_registerName("homeScreenImageForConfiguration:unlockedPosterSnapshot:screen:imageScaleRelativeToScreen:options:completion:")) : NULL;
	if (m != NULL && home_orig == NULL) {
		home_orig = (home_fn)method_setImplementation(m, (IMP)home_hook);
	}
	Class surface = objc_getClass("IOSurface");
	Method s = surface != Nil ? class_getClassMethod(surface, sel_registerName("bs_IOSurfaceWithWidth:height:options:")) : NULL;
	if (s != NULL && surf_orig == NULL) {
		surf_orig = (surf_fn)method_setImplementation(s, (IMP)surf_hook);
	}
	NSLog(CFSTR("SCREENPROBE: hooks builder %d surface %d"), home_orig != NULL, surf_orig != NULL);
}

static void
probe(void *context)
{
	static unsigned count;
	if (count == 0) {
		install_hooks();
	}
	Class screen_class = objc_getClass("UIScreen");
	id screen = screen_class != Nil ? send((id)screen_class, "mainScreen") : nil;
	id screens = screen_class != Nil ? send((id)screen_class, "screens") : nil;
	CGRect b = rect(screen, "bounds"), r = rect(screen, "_referenceBounds"), n = rect(screen, "nativeBounds");
	id identity = screen != nil && class_respondsToSelector(object_getClass(screen), sel_registerName("displayIdentity")) ?
	    send(screen, "displayIdentity") : nil;

	NSLog(CFSTR("SCREENPROBE: %u: mainScreen %p of %ld screens; bounds %gx%g, _referenceBounds %gx%g, nativeBounds %gx%g, "
	    "scale %g, nativeScale %g, _pointsPerInch %g; identity %@"), count, screen,
	    screens != nil ? (long)((CFIndex (*)(id, SEL))objc_msgSend)(screens, sel_registerName("count")) : -1L,
	    b.size.width, b.size.height, r.size.width, r.size.height, n.size.width, n.size.height, number(screen, "scale"),
	    number(screen, "nativeScale"), number(screen, "_pointsPerInch"), identity);
	if (count++ < 6) {
		dispatch_after_f(dispatch_time(DISPATCH_TIME_NOW, 30 * NSEC_PER_SEC), dispatch_get_main_queue(), NULL, probe);
	}
}

__attribute__((constructor)) static void
screenprobe_init(void)
{
	dispatch_after_f(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC), dispatch_get_main_queue(), NULL, probe);
}
