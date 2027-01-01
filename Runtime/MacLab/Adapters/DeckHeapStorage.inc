// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 GeekerwanLab
// Additional permission under GPL-3.0 section 7: see legal/LICENSE-EXCEPTION.md.

// Metal validates storage at sizing time too. The heap cost must describe
// the exact resource that the creation path will allocate on unified memory.
static MTLSizeAndAlign (*deckSizeTexture)(id, SEL, MTLTextureDescriptor *);
static MTLSizeAndAlign (*deckSizeBuffer)(id, SEL, NSUInteger, MTLResourceOptions);

static MTLSizeAndAlign deckHeapTextureSize(id device, SEL sel, MTLTextureDescriptor *descriptor) {
    return deckSizeTexture(device, sel, sharedTexture(descriptor));
}

static MTLSizeAndAlign deckHeapBufferSize(id device, SEL sel, NSUInteger length, MTLResourceOptions options) {
    return deckSizeBuffer(device, sel, length, shared(options));
}

static void DeckInstallHeapSizing(Class device) {
    replace(device, @selector(heapTextureSizeAndAlignWithDescriptor:),
            (IMP)deckHeapTextureSize, (void **)&deckSizeTexture);
    replace(device, @selector(heapBufferSizeAndAlignWithLength:options:),
            (IMP)deckHeapBufferSize, (void **)&deckSizeBuffer);
}
