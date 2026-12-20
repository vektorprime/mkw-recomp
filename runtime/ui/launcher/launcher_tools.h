// The Tools page's jobs (ui/launcher/launcher_tools.cpp): a script of tools/prepare (saves.py, steam.py) run with the
// package's Python in a child process, one at a time, off the UI thread; its last output line is kept ("done ..." or
// "error <code> <detail>", the scripts' own protocol).
#pragma once

enum ToolPhase { TOOL_IDLE, TOOL_RUNNING, TOOL_DONE, TOOL_FAILED };

typedef struct {
    int phase;       // ToolPhase
    int job;         // the caller's id of what ran: which row shows the result
    char line[600];  // the script's last line, without "done " / "error "
} ToolState;

// script: under tools/ ("prepare/saves.py"); args: after it, NULL-terminated, at most 12. 0 when a job already runs or
// the package has no Python (a development build).
int tool_start(const char *exe_dir, int job, const char *script, const char *const *args);
ToolState tool_state(void);   // a copy, any time

// Import a save (discussion #984): the job id both start screens show the result under (after their JOB_BACKUP 1 and
// JOB_STEAM 2). save_import_pick asks for the folder (browse_dialog); save_import_poll, once a frame on the UI thread,
// starts saves.py import for the player with the folder picked since, after logging it. 1 when it started.
enum { TOOL_JOB_SAVE_IMPORT = 3 };
void save_import_pick(void *sdl_window, const char *title);
int save_import_poll(const char *exe_dir, const char *player_dir, const char *backups, const char *player_name);
// The row's note in the menu language: what it does, or the last import's result (*bad: a failure).
void save_import_note(const ToolState &job, const char *player_name, char *out, size_t cap, bool *bad);
