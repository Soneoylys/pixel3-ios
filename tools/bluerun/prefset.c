/*
 * prefset DOMAIN KEY true|false|INT [USER]: set a preference through cfprefsd for USER (default mobile), so the
 * file keeps its owner and cfprefsd's cache agrees. Prints the value read back.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv)
{
	if (argc < 4) {
		fprintf(stderr, "usage: prefset DOMAIN KEY true|false|INT [USER]\n");
		return 2;
	}
	CFStringRef dom = CFStringCreateWithCString(NULL, argv[1], kCFStringEncodingUTF8);
	CFStringRef key = CFStringCreateWithCString(NULL, argv[2], kCFStringEncodingUTF8);
	CFStringRef user = CFStringCreateWithCString(NULL, argc > 4 ? argv[4] : "mobile", kCFStringEncodingUTF8);
	CFPropertyListRef v;
	if (!strcmp(argv[3], "true"))
		v = kCFBooleanTrue;
	else if (!strcmp(argv[3], "false"))
		v = kCFBooleanFalse;
	else {
		long n = strtol(argv[3], NULL, 0);
		v = CFNumberCreate(NULL, kCFNumberLongType, &n);
	}
	CFPreferencesSetValue(key, v, dom, user, kCFPreferencesAnyHost);
	Boolean ok = CFPreferencesSynchronize(dom, user, kCFPreferencesAnyHost);
	CFPropertyListRef r = CFPreferencesCopyValue(key, dom, user, kCFPreferencesAnyHost);
	char b[64] = "(none)";
	if (r && CFGetTypeID(r) == CFBooleanGetTypeID())
		snprintf(b, sizeof(b), "%s", CFBooleanGetValue(r) ? "true" : "false");
	else if (r && CFGetTypeID(r) == CFNumberGetTypeID()) {
		long n = 0;
		CFNumberGetValue(r, kCFNumberLongType, &n);
		snprintf(b, sizeof(b), "%ld", n);
	}
	printf("prefset: %s %s -> %s (sync %d)\n", argv[1], argv[2], b, ok);
	return ok ? 0 : 1;
}
