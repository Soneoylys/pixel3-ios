// ragged.metal - kernels for gpu/metal/test/ragged.mm: one word per thread of a dispatchThreads grid.
#include <metal_stdlib>
using namespace metal;

// Reads only its grid position: the runtime runs it in grid tiles.
kernel void mark(device uint *out [[buffer(0)]], uint2 gid [[thread_position_in_grid]], uint2 grid [[threads_per_grid]])
{
	out[gid.y * grid.x + gid.x] = 1;
}

// Also reads its threadgroup's size: the runtime runs its partial-threadgroups variant.
kernel void mark_tg(device uint *out [[buffer(0)]], uint2 gid [[thread_position_in_grid]], uint2 grid [[threads_per_grid]],
		    uint2 tpt [[threads_per_threadgroup]])
{
	out[gid.y * grid.x + gid.x] = 1 + (tpt.x == 0);
}

// A plane of a YCbCr IOSurface as a texture: luma R8Uint, chroma R16Uint (Core Image's 420f writes).
kernel void plane8(texture2d<uint, access::write> t [[texture(0)]], uint2 gid [[thread_position_in_grid]])
{
	t.write(uint4(0x5a), gid);
}

kernel void plane16(texture2d<uint, access::write> t [[texture(0)]], uint2 gid [[thread_position_in_grid]])
{
	t.write(uint4(0x5a5a), gid);
}

// The whole YCbCr surface as one texture (format 540, Core Image's 420f target): a float colour per pixel.
kernel void ycc(texture2d<float, access::write> t [[texture(0)]], uint2 gid [[thread_position_in_grid]])
{
	t.write(float4(0.5, 0.3, 0.7, 1.0), gid);
}

// A full-viewport triangle and a constant colour, drawn into the YCbCr texture.
vertex float4 full_vs(uint vid [[vertex_id]])
{
	const float2 p[3] = {float2(-1, -1), float2(3, -1), float2(-1, 3)};
	return float4(p[vid], 0, 1);
}

fragment float4 full_fs()
{
	return float4(0.5, 0.3, 0.7, 1.0);
}
