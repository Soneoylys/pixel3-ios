/*
 * bkctl: a BiometricKit client for checking the Touch ID chain on the phone (biometrickitd -module 1 + libBKDM1 +
 * SweetMesa + sweetfpcd). Looking up the manager also launches biometrickitd (launchd on demand).
 *
 *   bkctl state        manager, device availability, enrolled identities (count and uuids)
 *   bkctl notify NAME  notify_post(NAME), e.g. com.apple.mobile.keybagd.lock_status (biometrickitd's launch event)
 *
 * Signed with bkctl.ent (com.apple.private.bmk.allow). No finger data is printed.
 */
#import <Foundation/Foundation.h>
#include <dlfcn.h>
#include <notify.h>
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv)
{
	if (argc >= 3 && strcmp(argv[1], "notify") == 0) {
		uint32_t r = notify_post(argv[2]);
		printf("bkctl: notify_post %s -> %u\n", argv[2], r);
		return r != 0;
	}
	@autoreleasepool {
		if (!dlopen("/System/Library/PrivateFrameworks/BiometricKit.framework/BiometricKit", RTLD_NOW)) {
			printf("bkctl: dlopen BiometricKit: %s\n", dlerror());
			return 2;
		}
		bool (*tid)(void) = (bool (*)(void))dlsym(RTLD_DEFAULT, "isTouchIDPlatform");
		void *mg = dlopen("/usr/lib/libMobileGestalt.dylib", RTLD_NOW);
		bool (*mgb)(CFStringRef) = mg ? (bool (*)(CFStringRef))dlsym(mg, "MGGetBoolAnswer") : NULL;
		printf("bkctl: isTouchIDPlatform %d, MG touch-id %d\n", tid ? tid() : -1, mgb ? mgb(CFSTR("touch-id")) : -1);
		Class BK = NSClassFromString(@"BiometricKit");
		id mgr = [BK performSelector:@selector(manager)];
		printf("bkctl: manager %s\n", mgr ? [[mgr description] UTF8String] : "(nil)");
		if (!mgr)
			return 1;
		SEL s;
		if ([mgr respondsToSelector:(s = NSSelectorFromString(@"isTouchIDCapable")) ])
			printf("bkctl: isTouchIDCapable %d\n", (int)(intptr_t)[mgr performSelector:s]);
		if ([mgr respondsToSelector:(s = NSSelectorFromString(@"deviceAvailable"))])
			printf("bkctl: deviceAvailable %d\n", (int)(intptr_t)[mgr performSelector:s]);
		if ([mgr respondsToSelector:(s = NSSelectorFromString(@"identities:"))]) {
			NSArray *ids = [mgr performSelector:s withObject:nil];
			printf("bkctl: identities %lu\n", (unsigned long)ids.count);
			for (id i in ids)
				printf("bkctl:   %s\n", [[i description] UTF8String]);
		}
	}
	return 0;
}
