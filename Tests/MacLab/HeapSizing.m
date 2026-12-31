// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 GeekerwanLab
// Additional permission under GPL-3.0 section 7: see legal/LICENSE-EXCEPTION.md.
// Sizing and creation use the generated storage adapter with synthetic heaps.
// No Metal commands or memory allocations on a GPU.
#import <Metal/Metal.h>
#import <objc/runtime.h>
#include <assert.h>
#include "translation/Metal/StorageModes.h"

// Metal requires the allocation and heap storage modes to match.
void AKInstallManagedStorage(Class);
void AKLog(NSString *format, ...) { (void)format; }
void DeckInstallDepthFormats(void) {}
void DeckTrackTexelBufferClass(Class cls) { (void)cls; }
static NSUInteger depthChecks;
void DeckTrackDepthTexture(id<MTLTexture> texture) { if (texture) ++depthChecks; }

@interface Resource : NSObject
@property MTLStorageMode storageMode;
@property NSUInteger length;
@end
@implementation Resource @end

@interface Heap : NSObject
@property MTLStorageMode storageMode;
@property NSUInteger bufferOffset, textureOffset, length, calls;
@property MTLResourceOptions options;
@property(strong) MTLTextureDescriptor *texture;
@property BOOL fail;
@end
@implementation Heap
- (id)texture:(MTLTextureDescriptor *)desc offset:(NSUInteger)offset {
    ++_calls;
    _texture = desc;
    _textureOffset = offset;
    return !_fail && desc.storageMode == _storageMode ? [Resource new] : nil;
}
- (id)buffer:(NSUInteger)length options:(MTLResourceOptions)options offset:(NSUInteger)offset {
    ++_calls;
    _length = length;
    _options = options;
    _bufferOffset = offset;
    if (_fail || ((options & MTLResourceStorageModeMask) >> MTLResourceStorageModeShift) != _storageMode) return nil;
    Resource *resource = [Resource new];
    resource.storageMode = _storageMode;
    resource.length = length;
    return resource;
}
@end

@interface Automatic : Heap @end
@implementation Automatic
- (id)newTextureWithDescriptor:(MTLTextureDescriptor *)desc { return [self texture:desc offset:0]; }
- (id)newBufferWithLength:(NSUInteger)length options:(MTLResourceOptions)options {
    return [self buffer:length options:options offset:0];
}
@end
@interface Placed : Heap @end
@implementation Placed
- (id)newTextureWithDescriptor:(MTLTextureDescriptor *)desc offset:(NSUInteger)offset {
    return [self texture:desc offset:offset];
}
- (id)newBufferWithLength:(NSUInteger)length options:(MTLResourceOptions)options offset:(NSUInteger)offset {
    return [self buffer:length options:options offset:offset];
}
@end
@interface Child : Placed @end
@implementation Child @end

@interface SizingDevice : NSObject
@property(strong) MTLTextureDescriptor *texture;
@property MTLResourceOptions options;
@property Class heapClass;
@end
@implementation SizingDevice
- (Heap *)newHeapWithDescriptor:(MTLHeapDescriptor *)desc {
    Heap *heap = [_heapClass new];
    heap.storageMode = desc.storageMode;
    return heap;
}
- (MTLSizeAndAlign)heapTextureSizeAndAlignWithDescriptor:(MTLTextureDescriptor *)descriptor {
    _texture = descriptor;
    return (MTLSizeAndAlign){descriptor.width * descriptor.height, 64};
}
- (MTLSizeAndAlign)heapBufferSizeAndAlignWithLength:(NSUInteger)length options:(MTLResourceOptions)options {
    _options = options;
    return (MTLSizeAndAlign){length, 32};
}
@end

static void heapChecks(SizingDevice *device, Class cls, BOOL placed) {
    device.heapClass = cls;
    for (NSNumber *value in @[@(AKStorageManaged), @0, @2]) {
        NSUInteger mode = value.unsignedIntegerValue;
        MTLHeapDescriptor *d = [MTLHeapDescriptor new];
        d.type = placed ? MTLHeapTypePlacement : MTLHeapTypeAutomatic;
        d.storageMode = (MTLStorageMode)mode;
        d.cpuCacheMode = MTLCPUCacheModeWriteCombined;
        d.size = 1 << 20;
        Heap *heap = [device newHeapWithDescriptor:d];
        assert(d.storageMode == mode && heap.storageMode == AKTranslatedStorageMode(mode));
        assert([heap respondsToSelector:@selector(newTextureWithDescriptor:offset:)] == placed);
        assert([heap respondsToSelector:@selector(newBufferWithLength:options:)] != placed);
        MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                              width:63 height:31 mipmapped:NO];
        desc.storageMode = (MTLStorageMode)mode;
        desc.cpuCacheMode = d.cpuCacheMode;
        desc.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
        MTLResourceOptions flags = MTLResourceCPUCacheModeWriteCombined | MTLResourceHazardTrackingModeTracked;
        MTLResourceOptions options = flags | (mode << MTLResourceStorageModeShift);
        [device heapTextureSizeAndAlignWithDescriptor:desc];
        [device heapBufferSizeAndAlignWithLength:1234 options:options];
        NSUInteger before = depthChecks;
        __weak id oldTexture, oldBuffer;
        @autoreleasepool {
            id texture, buffer;
            @autoreleasepool {
                texture = placed ? [(Placed *)heap newTextureWithDescriptor:desc offset:4096] :
                                   [(Automatic *)heap newTextureWithDescriptor:desc];
                buffer = placed ? [(Placed *)heap newBufferWithLength:1234 options:options offset:32768] :
                                  [(Automatic *)heap newBufferWithLength:1234 options:options];
                oldTexture = texture;
                oldBuffer = buffer;
            }
            assert(texture && buffer && oldTexture == texture && oldBuffer == buffer);
            assert(heap.calls == 2 && depthChecks == before + 1);
            assert(heap.textureOffset == (placed ? 4096 : 0) && heap.bufferOffset == (placed ? 32768 : 0));
            assert(heap.length == 1234 && heap.options == device.options);
            assert(heap.texture.storageMode == device.texture.storageMode && desc.storageMode == mode);
            assert(heap.texture.cpuCacheMode == d.cpuCacheMode && heap.texture.usage == desc.usage);
            assert(heap.texture.pixelFormat == desc.pixelFormat && heap.texture.width == 63 && heap.texture.height == 31);
            assert((heap.texture == desc) == (mode != AKStorageManaged));
            if (heap.storageMode == MTLStorageModeShared)
                assert([buffer respondsToSelector:NSSelectorFromString(@"didModifyRange:")]);
        }
        assert(!oldTexture && !oldBuffer);
        if (placed) {
            heap.fail = YES;
            assert(![(Placed *)heap newTextureWithDescriptor:desc offset:4096]);
            assert(![(Placed *)heap newBufferWithLength:1234 options:options offset:32768]);
            assert(heap.calls == 4 && depthChecks == before + 1);
        }
    }
}

int main(void) {
    @autoreleasepool {
        SizingDevice *device = [SizingDevice new];
        AKInstallManagedStorage(device.class);
        for (NSUInteger mode = 0; mode <= 3; ++mode) {
            MTLTextureDescriptor *d = [MTLTextureDescriptor new];
            d.textureType = MTLTextureType3D;
            d.storageMode = (MTLStorageMode)mode;
            d.width = 8;
            d.height = 4;
            d.depth = 2;
            d.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
            MTLSizeAndAlign cost = [device heapTextureSizeAndAlignWithDescriptor:d];
            assert(cost.size == 32 && cost.align == 64);
            assert((d == device.texture) == (mode != AKStorageManaged));
            assert(d.storageMode == mode && device.texture.storageMode == (mode == AKStorageManaged ? 0 : mode));
            assert(device.texture.depth == 2 && device.texture.textureType == MTLTextureType3D &&
                   device.texture.usage == d.usage);
            MTLResourceOptions flags = MTLResourceCPUCacheModeWriteCombined | MTLResourceHazardTrackingModeTracked;
            MTLResourceOptions options = flags | (mode << MTLResourceStorageModeShift);
            cost = [device heapBufferSizeAndAlignWithLength:1234 options:options];
            assert(cost.size == 1234 && cost.align == 32);
            assert(device.options == (mode == AKStorageManaged ? flags : options));
        }
        if (![NSProcessInfo.processInfo.arguments containsObject:@"placement-first"]) {
            heapChecks(device, Automatic.class, NO);
            heapChecks(device, Placed.class, YES);
            heapChecks(device, Child.class, YES);
        } else {
            heapChecks(device, Child.class, YES);
            heapChecks(device, Placed.class, YES);
            heapChecks(device, Automatic.class, NO);
        }
        heapChecks(device, Child.class, YES);
        puts("PASS: Metal heap sizing and creation agree, descriptor and non-storage options preserved");
    }
}
