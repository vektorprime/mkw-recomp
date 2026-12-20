// The title screen's music (MKW_TITLE_MUSIC, Sound tab; discussion #790): "original" plays the game's own title theme;
// "random" picks, once per start, one of a few looping menu themes of the game and serves it wherever the game opens
// its title theme. romfs_open asks here with the path it was given; the answer is another RomFS path, opened in its
// place (mods' overlays of that track still apply), and the handle keeps the asked path, so the music volume of
// audio_tags.c still counts it as music.
//
// The title theme is BGM_Seq_Title.bwav, or BGM_Seq_Title_IntroBrassCut.bwav without its brass opening; both are
// replaced by the same pick. Its three closing pieces (_Outro00-02), played when the title is left, stay the game's.
// The pool holds only full looping themes of the menus, whose loop the game reads from the file itself (BWAV carries
// its loop points): the Jukebox files are mostly short closing pieces, and a race's themes start with a countdown cue.
#include <stdint.h>
#include <string.h>

#include "cfg.h"
#include "fs.h"
#include "host.h"
#include "platform/platform.h"

#define STREAM "Sound/Resource/Stream/"

static const char *const title_paths[] = {STREAM "BGM_Seq_Title.bwav", STREAM "BGM_Seq_Title_IntroBrassCut.bwav"};

// The themes "random" picks from; the first two are the title's own, so the original keeps its chance.
static const char *const pool[] = {
    STREAM "BGM_Seq_Title.bwav",       STREAM "BGM_Seq_Title_IntroBrassCut.bwav", STREAM "BGM_Seq_StageSelect.bwav",
    STREAM "BGM_Seq_Watch.bwav",       STREAM "BGM_Seq_Replay.bwav",
};

// The pool's entry for a seed (the start's clock): split from romfs_title_music so a test can drive it.
const char *romfs_title_music_pick(uint64_t seed) {
    seed ^= seed >> 33, seed *= 0xff51afd7ed558ccdull, seed ^= seed >> 33;   // the clock's low bits move, the rest less
    return pool[seed % (sizeof pool / sizeof *pool)];
}

const char *romfs_title_music(const char *path) {
    int title = 0;
    for (size_t k = 0; k < sizeof title_paths / sizeof *title_paths; k++) title |= !strcmp(path, title_paths[k]);
    if (!title || strcmp(cfg_value("MKW_TITLE_MUSIC"), "random")) return NULL;
    static const char *pick;   // one theme for the whole start: the title is opened again when the game comes back to it
    const char *p = __atomic_load_n(&pick, __ATOMIC_ACQUIRE), *none = NULL;
    if (p) return p;
    p = romfs_title_music_pick(plat_now_ns());
    if (__atomic_compare_exchange_n(&pick, &none, p, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        rt_log("fs: title music: %s (MKW_TITLE_MUSIC=random)", p + sizeof STREAM - 1);
    return __atomic_load_n(&pick, __ATOMIC_ACQUIRE);
}
