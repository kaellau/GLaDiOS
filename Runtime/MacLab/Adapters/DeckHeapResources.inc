// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 GeekerwanLab
// Additional permission under GPL-3.0 section 7: see legal/LICENSE-EXCEPTION.md.

// Placement and automatic heaps may have different classes. Capture each
// concrete method before the optional BC adapter adds its own wrapper.
static char deckHeapResourcesKey;
typedef id (*DeckPlacedBuffer)(id, SEL, NSUInteger, MTLResourceOptions, NSUInteger) RETAINED;
typedef id (*DeckPlacedTexture)(id, SEL, MTLTextureDescriptor *, NSUInteger) RETAINED;

static Method deckHeapMethod(Class cls, SEL selector) {
    Method method = class_getInstanceMethod(cls, selector);
    if (!method) return NULL;
    // Inherited wrappers already include this class. Do not wrap them again,
    // especially if a converted texture has another adapter above ours.
    for (Class parent = class_getSuperclass(cls); parent; parent = class_getSuperclass(parent)) {
        if (class_getInstanceMethod(parent, selector) != method) break;
        if (objc_getAssociatedObject(parent, &deckHeapResourcesKey)) return NULL;
    }
    return method;
}

static void deckTrackHeapResources(Class cls) {
    if (!cls || objc_getAssociatedObject(cls, &deckHeapResourcesKey)) return;
    @synchronized (MTLHeapDescriptor.class) {
        if (objc_getAssociatedObject(cls, &deckHeapResourcesKey)) return;
        SEL sel = @selector(newBufferWithLength:options:);
        Method method = deckHeapMethod(cls, sel);
        if (method) {
            LengthCreator prior = (LengthCreator)method_getImplementation(method);
            IMP body = imp_implementationWithBlock(^id(id heap, NSUInteger length, MTLResourceOptions options) RETAINED {
                id buffer = prior(heap, sel, length, shared(options));
                allowModifiedRange(buffer);
                return buffer;
            });
            class_replaceMethod(cls, sel, body, method_getTypeEncoding(method));
        }
        sel = @selector(newBufferWithLength:options:offset:);
        method = deckHeapMethod(cls, sel);
        if (method) {
            DeckPlacedBuffer prior = (DeckPlacedBuffer)method_getImplementation(method);
            IMP body = imp_implementationWithBlock(^id(id heap, NSUInteger length, MTLResourceOptions options, NSUInteger offset) RETAINED {
                id buffer = prior(heap, sel, length, shared(options), offset);
                allowModifiedRange(buffer);
                return buffer;
            });
            class_replaceMethod(cls, sel, body, method_getTypeEncoding(method));
        }
        sel = @selector(newTextureWithDescriptor:);
        method = deckHeapMethod(cls, sel);
        if (method) {
            DescriptorCreator prior = (DescriptorCreator)method_getImplementation(method);
            IMP body = imp_implementationWithBlock(^id(id heap, MTLTextureDescriptor *descriptor) RETAINED {
                id texture = prior(heap, sel, sharedTexture(descriptor));
                DeckTrackDepthTexture(texture);
                return texture;
            });
            class_replaceMethod(cls, sel, body, method_getTypeEncoding(method));
        }
        sel = @selector(newTextureWithDescriptor:offset:);
        method = deckHeapMethod(cls, sel);
        if (method) {
            DeckPlacedTexture prior = (DeckPlacedTexture)method_getImplementation(method);
            IMP body = imp_implementationWithBlock(^id(id heap, MTLTextureDescriptor *descriptor, NSUInteger offset) RETAINED {
                id texture = prior(heap, sel, sharedTexture(descriptor), offset);
                DeckTrackDepthTexture(texture);
                return texture;
            });
            class_replaceMethod(cls, sel, body, method_getTypeEncoding(method));
        }
        objc_setAssociatedObject(cls, &deckHeapResourcesKey, @YES, OBJC_ASSOCIATION_RETAIN);
    }
}
