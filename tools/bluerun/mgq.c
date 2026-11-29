/*
 * mgq: print MobileGestalt answers (MGCopyAnswer) for the keys given, for bluesh run.
 *
 *   tools/bluesh.py run -t 20 /usr/local/bin/mgq bluetooth BluetoothAddress ...
 */
#include <CoreFoundation/CoreFoundation.h>
#include <stdio.h>

extern CFTypeRef MGCopyAnswer(CFStringRef key, CFDictionaryRef options);

int main(int argc, char **argv)
{
	for (int i = 1; i < argc; i++) {
		CFStringRef k = CFStringCreateWithCString(NULL, argv[i], kCFStringEncodingUTF8);
		CFTypeRef v = MGCopyAnswer(k, NULL);
		char buf[512] = "(null)";
		if (v) {
			CFStringRef d = CFCopyDescription(v);
			CFStringGetCString(d, buf, sizeof(buf), kCFStringEncodingUTF8);
			CFRelease(d);
			CFRelease(v);
		}
		printf("%s = %s\n", argv[i], buf);
		CFRelease(k);
	}
	return 0;
}
