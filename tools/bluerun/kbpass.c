// kbpass.c - set, change, check or clear the device passcode through MobileKeyBag (keybagd), without Settings'
// keypad, whose scripted taps are dropped (mem10-11). For the passcode tests (kernel 0246/0253, bluepasscode=1).
//
//   kbpass state                 MKBGetDeviceLockState: sls (0 unlocked, 1 locked, 3 no passcode)
//   kbpass set NEW               MKBKeyBagChangeSystemSecret(NULL, NEW)
//   kbpass change OLD NEW        MKBKeyBagChangeSystemSecret(OLD, NEW)
//   kbpass clear OLD             MKBKeyBagChangeSystemSecret(OLD, NULL)
//   kbpass unlock PASS           MKBUnlockDevice(PASS)
//
// Sets keybagd's passcode only: ManagedConfiguration's record (Settings' "Turn Passcode Off") is not updated.
// Signed with kbpass.ent (com.apple.keystore.device, com.apple.mobile.keybagd.xpc).
//
// Copyright (c) 2026 pixel3-ios. MIT licence.
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>

typedef int (*change_fn)(CFDataRef, CFDataRef, CFDictionaryRef);
typedef int (*state_fn)(CFDictionaryRef);
typedef int (*unlock_fn)(CFDataRef, CFDictionaryRef);

static CFDataRef data(const char *s)
{
	return s ? CFDataCreate(NULL, (const UInt8 *)s, (CFIndex)strlen(s)) : NULL;
}

static void show_state(state_fn st)
{
	printf("kbpass: lock state %d (0 unlocked, 1 locked, 3 no passcode)\n", st(NULL));
}

int main(int argc, char **argv)
{
	void *h = dlopen("/System/Library/PrivateFrameworks/MobileKeyBag.framework/MobileKeyBag", RTLD_NOW);
	if (!h) { printf("kbpass: %s\n", dlerror()); return 1; }
	change_fn change = (change_fn)dlsym(h, "MKBKeyBagChangeSystemSecret");
	state_fn state = (state_fn)dlsym(h, "MKBGetDeviceLockState");
	unlock_fn unlock = (unlock_fn)dlsym(h, "MKBUnlockDevice");
	if (!change || !state || !unlock) { printf("kbpass: missing MobileKeyBag symbols\n"); return 1; }
	if (argc < 2 || !strcmp(argv[1], "state")) { show_state(state); return 0; }
	int rc;
	if (!strcmp(argv[1], "set") && argc == 3) rc = change(NULL, data(argv[2]), NULL);
	else if (!strcmp(argv[1], "change") && argc == 4) rc = change(data(argv[2]), data(argv[3]), NULL);
	else if (!strcmp(argv[1], "clear") && argc == 3) rc = change(data(argv[2]), NULL, NULL);
	else if (!strcmp(argv[1], "unlock") && argc == 3) rc = unlock(data(argv[2]), NULL);
	else { printf("usage: kbpass state | set NEW | change OLD NEW | clear OLD | unlock PASS\n"); return 2; }
	printf("kbpass: %s -> %d\n", argv[1], rc);
	show_state(state);
	return rc ? 1 : 0;
}
