// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <stdbool.h>

// Main-thread only, one instance for the scene that launched the player.
// A swipe can be cancelled without the app ever entering the background.
typedef struct {
    bool inactive;
    bool hidden;
} DeckFM27Switch;

enum DeckFM27Event { FMWillDeactivate, FMEnteredBackground, FMActivated };
enum DeckFM27Action { FMResign = 1, FMHide = 2, FMShow = 4, FMResume = 8 };

static inline unsigned DeckFM27Transition(DeckFM27Switch *state, enum DeckFM27Event event) {
    if (event == FMActivated) {
        if (!state->inactive) return 0;
        unsigned actions = FMResume | (state->hidden ? FMShow : 0);
        *state = (DeckFM27Switch){0};
        return actions;
    }
    unsigned actions = state->inactive ? 0 : FMResign;
    state->inactive = true;
    if (event == FMEnteredBackground && !state->hidden) {
        state->hidden = true;
        actions |= FMHide;
    }
    return actions;
}
