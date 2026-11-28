// ragged.mm - BlueMetal checks for Core Image's 420f writes, through MTLCreateSystemDefaultDevice (the plugin, BLUE_METAL=1):
//
//   - dispatchThreads over grids that are not whole threadgroups (748 x 561, 563 x 750, ...): the words no thread wrote;
//   - the planes of CoreVideo 420f IOSurfaces written by a compute kernel through R8Uint / R16Uint plane textures;
//   - the whole surface as one format-540 (YCbCr) texture: a clear, a compute write, a draw, a draw in 512 tiles.
//
//   ragged [METALLIB]          default /usr/local/share/ragged.metallib (gpu/metal/test/ragged.metal)
//
// Build (Xcode 15.4):
//   xcrun -sdk iphoneos metal -std=ios-metal2.4 -mios-version-min=16.0 -o ragged.metallib ragged.metal
//   xcrun -sdk iphoneos clang++ -arch arm64 -mios-version-min=16.0 -O2 -fobjc-arc -std=c++17 -x objective-c++ ragged.mm \
//     -framework Foundation -framework Metal -framework IOSurface -framework CoreVideo -o ragged && codesign -f -s - ragged
//
// mem10 (2026-11-29): every ragged grid and every plane write ran in full; a clear and draws into a format-540 texture
// wrote both planes; a compute write into it wrote neither plane (all bytes left 0).
//
// Copyright (c) 2026 pixel3-ios. MIT licence.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurfaceRef.h>
#import <CoreVideo/CoreVideo.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv)
{
	@autoreleasepool {
		setenv("BLUE_METAL", "1", 1);
		id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
		if (!dev) { printf("ragged: no device\n"); return 1; }
		printf("ragged: device %s\n", dev.name.UTF8String);
		NSString *path = @(argc > 1 ? argv[1] : "/usr/local/share/ragged.metallib");
		NSError *err = nil;
		id<MTLLibrary> lib = [dev newLibraryWithURL:[NSURL fileURLWithPath:path] error:&err];
		if (!lib) { printf("ragged: library: %s\n", err.description.UTF8String); return 1; }
		id<MTLCommandQueue> q = [dev newCommandQueue];
		const unsigned grids[][2] = {{748, 561}, {563, 750}, {1496, 1122}, {256, 256}};
		const unsigned groups[][2] = {{96, 1}, {32, 8}, {16, 16}, {64, 4}, {32, 32}, {8, 8}};
		int bad = 0;
		for (NSString *name in @[@"mark", @"mark_tg"]) {
			id<MTLComputePipelineState> ps = [dev newComputePipelineStateWithFunction:[lib newFunctionWithName:name] error:&err];
			if (!ps) { printf("ragged: %s: %s\n", name.UTF8String, err.description.UTF8String); return 1; }
			for (auto &g : grids) {
				for (auto &t : groups) {
					if (t[0] * t[1] > ps.maxTotalThreadsPerThreadgroup) continue;
					const size_t n = (size_t)g[0] * g[1];
					id<MTLBuffer> b = [dev newBufferWithLength:n * 4 options:MTLResourceStorageModeShared];
					memset(b.contents, 0, n * 4);
					id<MTLCommandBuffer> cb = [q commandBuffer];
					id<MTLComputeCommandEncoder> e = [cb computeCommandEncoder];
					[e setComputePipelineState:ps];
					[e setBuffer:b offset:0 atIndex:0];
					[e dispatchThreads:MTLSizeMake(g[0], g[1], 1) threadsPerThreadgroup:MTLSizeMake(t[0], t[1], 1)];
					[e endEncoding];
					[cb commit];
					[cb waitUntilCompleted];
					const uint32_t *w = (const uint32_t *)b.contents;
					size_t zero = 0;
					unsigned x0 = ~0u, x1 = 0, y0 = ~0u, y1 = 0;
					for (unsigned y = 0; y < g[1]; y++)
						for (unsigned x = 0; x < g[0]; x++)
							if (w[(size_t)y * g[0] + x] == 0) {
								zero++;
								if (x < x0) x0 = x;
								if (x > x1) x1 = x;
								if (y < y0) y0 = y;
								if (y > y1) y1 = y;
							}
					printf("ragged: %-7s grid %4ux%-4u group %2ux%-2u: %s", name.UTF8String, g[0], g[1], t[0], t[1],
					       cb.error ? cb.error.localizedDescription.UTF8String : "");
					if (zero) { printf("%zu missing, x %u..%u, y %u..%u\n", zero, x0, x1, y0, y1); bad = 1; }
					else printf("all ran\n");
				}
			}
		}
		// Planes of 420f IOSurfaces, written by a compute kernel through a texture over each plane.
		const unsigned sizes[][2] = {{1496, 1122}, {1126, 1500}, {504, 378}, {1024, 768}};
		for (auto &sz : sizes) {
			CVPixelBufferRef pb = NULL;
			NSDictionary *attrs = @{(id)kCVPixelBufferIOSurfacePropertiesKey: @{}};
			if (CVPixelBufferCreate(NULL, sz[0], sz[1], kCVPixelFormatType_420YpCbCr8BiPlanarFullRange,
						(__bridge CFDictionaryRef)attrs, &pb) != 0 || !CVPixelBufferGetIOSurface(pb)) {
				printf("ragged: no 420f surface %ux%u\n", sz[0], sz[1]);
				bad = 1;
				continue;
			}
			IOSurfaceRef s = CVPixelBufferGetIOSurface(pb);
			IOSurfaceLock(s, 0, NULL);
			for (int p = 0; p < 2; p++)
				memset(IOSurfaceGetBaseAddressOfPlane(s, p), 0, IOSurfaceGetBytesPerRowOfPlane(s, p) * IOSurfaceGetHeightOfPlane(s, p));
			IOSurfaceUnlock(s, 0, NULL);
			for (auto &tg : groups)
			for (int p = 0; p < 2; p++) {
				IOSurfaceLock(s, 0, NULL);
				memset(IOSurfaceGetBaseAddressOfPlane(s, p), 0, IOSurfaceGetBytesPerRowOfPlane(s, p) * IOSurfaceGetHeightOfPlane(s, p));
				IOSurfaceUnlock(s, 0, NULL);
				const unsigned pw = (unsigned)IOSurfaceGetWidthOfPlane(s, p), ph = (unsigned)IOSurfaceGetHeightOfPlane(s, p);
				const size_t rb = IOSurfaceGetBytesPerRowOfPlane(s, p), bpe = p ? 2 : 1;
				MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:p ? MTLPixelFormatR16Uint : MTLPixelFormatR8Uint
					width:pw height:ph mipmapped:NO];
				d.usage = MTLTextureUsageShaderWrite | MTLTextureUsageShaderRead;
				id<MTLTexture> t = [dev newTextureWithDescriptor:d iosurface:s plane:p];
				id<MTLComputePipelineState> ps = [dev newComputePipelineStateWithFunction:[lib newFunctionWithName:p ? @"plane16" : @"plane8"] error:&err];
				if (!t || !ps) { printf("ragged: plane %d texture or state: %s\n", p, err.description.UTF8String); bad = 1; continue; }
				id<MTLCommandBuffer> cb = [q commandBuffer];
				id<MTLComputeCommandEncoder> e = [cb computeCommandEncoder];
				[e setComputePipelineState:ps];
				[e setTexture:t atIndex:0];
				[e dispatchThreads:MTLSizeMake(pw, ph, 1) threadsPerThreadgroup:MTLSizeMake(tg[0], tg[1], 1)];
				[e endEncoding];
				[cb commit];
				[cb waitUntilCompleted];
				IOSurfaceLock(s, kIOSurfaceLockReadOnly, NULL);
				const uint8_t *base = (const uint8_t *)IOSurfaceGetBaseAddressOfPlane(s, p);
				size_t zero = 0, b0 = ~(size_t)0, b1 = 0, wrong = 0;
				for (unsigned y = 0; y < ph; y++)
					for (size_t x = 0; x < pw * bpe; x++) {
						const uint8_t v = base[y * rb + x];
						if (v == 0) { zero++; if (x < b0) b0 = x; if (x > b1) b1 = x; }
						else if (v != 0x5a) wrong++;
					}
				IOSurfaceUnlock(s, kIOSurfaceLockReadOnly, NULL);
				printf("ragged: 420f %4ux%-4u plane %d %ux%u group %ux%u rows %zu (%zu used): ", sz[0], sz[1], p, pw, ph, tg[0], tg[1], rb, pw * bpe);
				if (zero || wrong) { printf("%zu bytes 0 (row bytes %zu..%zu), %zu wrong\n", zero, b0, b1, wrong); bad = 1; }
				else printf("all written\n");
			}
			// The surface as one format-540 texture: a render pass clear, then a compute write; both planes checked.
			for (int mode = 0; mode < 4; mode++) {
				IOSurfaceLock(s, 0, NULL);
				for (int p = 0; p < 2; p++)
					memset(IOSurfaceGetBaseAddressOfPlane(s, p), 0, IOSurfaceGetBytesPerRowOfPlane(s, p) * IOSurfaceGetHeightOfPlane(s, p));
				IOSurfaceUnlock(s, 0, NULL);
				MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:(MTLPixelFormat)540 width:sz[0] height:sz[1] mipmapped:NO];
				d.usage = MTLTextureUsageShaderWrite | MTLTextureUsageShaderRead | MTLTextureUsageRenderTarget;
				id<MTLTexture> t = [dev newTextureWithDescriptor:d iosurface:s plane:0];
				if (!t) { printf("ragged: no format-540 texture over %ux%u\n", sz[0], sz[1]); bad = 1; break; }
				id<MTLCommandBuffer> cb = [q commandBuffer];
				if (mode == 0) {
					MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
					rp.colorAttachments[0].texture = t;
					rp.colorAttachments[0].loadAction = MTLLoadActionClear;
					rp.colorAttachments[0].storeAction = MTLStoreActionStore;
					rp.colorAttachments[0].clearColor = MTLClearColorMake(0.5, 0.3, 0.7, 1.0);
					[[cb renderCommandEncoderWithDescriptor:rp] endEncoding];
				} else if (mode >= 2) {
					MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new];
					pd.vertexFunction = [lib newFunctionWithName:@"full_vs"];
					pd.fragmentFunction = [lib newFunctionWithName:@"full_fs"];
					pd.colorAttachments[0].pixelFormat = (MTLPixelFormat)540;
					id<MTLRenderPipelineState> rs = [dev newRenderPipelineStateWithDescriptor:pd error:&err];
					if (!rs) { printf("ragged: draw state: %s\n", err.description.UTF8String); bad = 1; break; }
					MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
					rp.colorAttachments[0].texture = t;
					rp.colorAttachments[0].loadAction = MTLLoadActionDontCare;
					rp.colorAttachments[0].storeAction = MTLStoreActionStore;
					id<MTLRenderCommandEncoder> re = [cb renderCommandEncoderWithDescriptor:rp];
					[re setRenderPipelineState:rs];
					if (mode == 2) {
						[re drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
					} else {
						for (unsigned ty = 0; ty < sz[1]; ty += 512)
							for (unsigned tx = 0; tx < sz[0]; tx += 512) {
								const unsigned tw = MIN(512u, sz[0] - tx), th = MIN(512u, sz[1] - ty);
								[re setViewport:(MTLViewport){(double)tx, (double)ty, (double)tw, (double)th, 0, 1}];
								[re setScissorRect:(MTLScissorRect){tx, ty, tw, th}];
								[re drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
							}
					}
					[re endEncoding];
				} else {
					id<MTLComputePipelineState> ps = [dev newComputePipelineStateWithFunction:[lib newFunctionWithName:@"ycc"] error:&err];
					if (!ps) { printf("ragged: ycc: %s\n", err.description.UTF8String); bad = 1; break; }
					id<MTLComputeCommandEncoder> e = [cb computeCommandEncoder];
					[e setComputePipelineState:ps];
					[e setTexture:t atIndex:0];
					[e dispatchThreads:MTLSizeMake(sz[0], sz[1], 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
					[e endEncoding];
				}
				[cb commit];
				[cb waitUntilCompleted];
				IOSurfaceLock(s, kIOSurfaceLockReadOnly, NULL);
				for (int p = 0; p < 2; p++) {
					const uint8_t *base = (const uint8_t *)IOSurfaceGetBaseAddressOfPlane(s, p);
					const size_t rb = IOSurfaceGetBytesPerRowOfPlane(s, p), used = IOSurfaceGetWidthOfPlane(s, p) * (p ? 2 : 1);
					const unsigned ph = (unsigned)IOSurfaceGetHeightOfPlane(s, p);
					size_t zero = 0, b0 = ~(size_t)0, b1 = 0, r0 = ~(size_t)0, r1 = 0;
					for (unsigned y = 0; y < ph; y++)
						for (size_t x = 0; x < used; x++)
							if (base[y * rb + x] == 0) { zero++; if (x < b0) b0 = x; if (x > b1) b1 = x; if (y < r0) r0 = y; if (y > r1) r1 = y; }
					printf("ragged: 420f %4ux%-4u as 540, %s, plane %d (rows %zu, %zu used): ", sz[0], sz[1], (const char *[]){"clear", "compute", "draw", "draw in 512 tiles"}[mode], p, rb, used);
					if (zero) { printf("%zu bytes 0, row bytes %zu..%zu, rows %zu..%zu; byte 0 = %u\n", zero, b0, b1, r0, r1, base[0]); bad = 1; }
					else printf("all written (byte 0 = %u, byte 1 = %u)\n", base[0], base[1]);
				}
				IOSurfaceUnlock(s, kIOSurfaceLockReadOnly, NULL);
			}
			CVPixelBufferRelease(pb);
		}
		return bad;
	}
}
