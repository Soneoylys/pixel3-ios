/*
 * objccheck DYLIB CLASS [SEL...]: dlopen DYLIB, then print CLASS's own instance methods (name -> image+offset) and
 * where each SEL resolves (class_getMethodImplementation), to check a relinked image's ObjC metadata.
 */
#import <Foundation/Foundation.h>
#include <dlfcn.h>
#include <objc/runtime.h>
#include <stdio.h>

static void where(IMP p, char *b, size_t n)
{
	Dl_info d;
	if (dladdr((void *)p, &d) && d.dli_fname)
		snprintf(b, n, "%s+%#lx %s", strrchr(d.dli_fname, '/') + 1, (unsigned long)((char *)p - (char *)d.dli_fbase),
		    d.dli_sname ? d.dli_sname : "");
	else
		snprintf(b, n, "%p", (void *)p);
}

int main(int argc, char **argv)
{
	if (argc < 3)
		return 2;
	if (!dlopen(argv[1], RTLD_NOW)) {
		printf("objccheck: %s\n", dlerror());
		return 1;
	}
	Class c = objc_getClass(argv[2]);
	printf("objccheck: class %s %p super %s\n", argv[2], (__bridge void *)c, c ? class_getName(class_getSuperclass(c)) : "-");
	if (!c)
		return 1;
	unsigned n = 0;
	Method *ms = class_copyMethodList(c, &n);
	printf("objccheck: %u own instance methods\n", n);
	char b[256];
	for (unsigned i = 0; i < n && i < 400; i++) {
		where(method_getImplementation(ms[i]), b, sizeof(b));
		SEL s = method_getName(ms[i]);
		printf("  %s -> %s%s\n", sel_getName(s), b, s == sel_registerName(sel_getName(s)) ? "" : "  (SEL not uniqued)");
	}
	for (int i = 3; i < argc; i++) {
		where(class_getMethodImplementation(c, sel_registerName(argv[i])), b, sizeof(b));
		printf("objccheck: [%s %s] -> %s\n", argv[2], argv[i], b);
	}
	return 0;
}
