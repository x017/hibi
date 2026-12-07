/* Hibi for Web — a port of the hibi desktop workspace to CUI + WebAssembly.
 *
 * The desktop app is Python (nexa) with SQLite; this is the same app — a
 * local-first workspace for developers: workspaces, tasks on a board, notes,
 * a Pomodoro focus timer and a dashboard, reimplemented in C on top of CUI
 * (https://github.com/yappologistic/CUI) and compiled to WebAssembly.
 *
 * Data lives in the browser's localStorage as one escaped text blob, written
 * through a tiny JS bridge (see web/site/js/runtime.js). Nothing leaves the
 * page. Git integration, the CLI, tray and screenshots of the desktop build
 * are not portable to the web and are intentionally absent here.
 *
 * Layout of the file:
 *   1. JS bridge imports + storage (load/save, escaping)
 *   2. model + persistence
 *   3. quick-add grammar (#tag, !priority, today/tomorrow/next weekday/YYYY-MM-DD)
 *   4. views: dashboard, tasks (kanban + compact list), notes, pomodoro, settings
 *   5. shell: sidebar, frame, dialogs, command palette
 */
#include <cui/cui.h>
#include <cui/cui_app.h>

#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include <stdlib.h>
#include <time.h>
#include <ctype.h>
#include <math.h>

/* ------------------------------------------------------------------------ */
/* 1. JS bridge imports + storage                                            */
/* ------------------------------------------------------------------------ */

#define HIBI_IMPORT(name) __attribute__((import_module("env"), import_name(#name)))

double js_date_now(void) HIBI_IMPORT(js_date_now);   /* ms since the epoch */
int js_storage_save(const char *key, const char *value) HIBI_IMPORT(js_storage_save);
int js_storage_load(const char *key, char *buf, int cap) HIBI_IMPORT(js_storage_load);
int js_download(const char *name, const char *content) HIBI_IMPORT(js_download);
int js_beep(double freq, double ms) HIBI_IMPORT(js_beep);

#define STORAGE_KEY "hibi-web-v1"
#define BLOB_CAP (1 << 20)   /* 1 MiB ceiling for the serialized state */

static double now_ms(void) { return js_date_now(); }

/* --- escape / unescape --------------------------------------------------- */
/* Fields are separated by '|'; '\\', '|' and newlines are escaped. */

static bool sb_addn(char *out, size_t cap, size_t *pos, const char *s, size_t n) {
    if (*pos + n >= cap) return false;
    memcpy(out + *pos, s, n);
    *pos += n;
    out[*pos] = 0;
    return true;
}
static bool sb_add(char *out, size_t cap, size_t *pos, const char *s) { return sb_addn(out, cap, pos, s, strlen(s)); }
static bool sb_addf(char *out, size_t cap, size_t *pos, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    char tmp[256];
    vsnprintf(tmp, sizeof tmp, fmt, ap);
    va_end(ap);
    return sb_add(out, cap, pos, tmp);
}
static bool sb_esc(char *out, size_t cap, size_t *pos, const char *s) {
    if (!s) return true;
    for (const char *p = s; *p; p++) {
        char c = *p;
        if (c == '\\') { if (!sb_add(out, cap, pos, "\\\\")) return false; }
        else if (c == '|') { if (!sb_add(out, cap, pos, "\\p")) return false; }
        else if (c == '\n') { if (!sb_add(out, cap, pos, "\\n")) return false; }
        else if (c == '\r') { /* drop */ }
        else if (!sb_addn(out, cap, pos, p, 1)) return false;
    }
    return true;
}

/* Split one line at unescaped '|', unescaping in place. Returns field count. */
static int split_line(char *line, char **fields, int maxf) {
    int nf = 0;
    char *p = line;
    while (1) {
        char *w = p;
        char *r = p;
        if (nf >= maxf) break;
        while (*r) {
            if (*r == '\\' && (r[1] == 'n' || r[1] == 'p' || r[1] == '\\')) {
                char c = r[1];
                *w++ = (c == 'n') ? '\n' : (c == 'p') ? '|' : '\\';
                r += 2;
            } else if (*r == '|') {
                *w = 0;
                fields[nf++] = p;
                p = r + 1;
                goto next;
            } else {
                *w++ = *r++;
            }
        }
        *w = 0;
        fields[nf++] = p;
        return nf;
    next:;
        if (!*p) return nf;   /* trailing '|' ends the record without an empty field */
    }
    return nf;
}

/* ------------------------------------------------------------------------ */
/* 2. Model + persistence                                                    */
/* ------------------------------------------------------------------------ */

#define MAX_PROJECTS 16
#define MAX_TASKS    300
#define MAX_NOTES    200
#define MAX_LOGS     1200

#define COL_TODO 0
#define COL_DOING 1
#define COL_DONE 2

typedef struct {
    char id[16];
    char name[64];
    double created;
} hibi_project;

typedef struct {
    char id[16];
    char project[16];
    char title[160];
    char desc[256];
    char priority[8];     /* low | medium | high | urgent */
    int col;              /* COL_* */
    int progress;         /* 0..100 */
    int milestone;
    char milestone_label[64];
    char due[12];         /* YYYY-MM-DD or empty */
    char tags[160];       /* comma separated */
    double created;
    double completed_at;  /* 0 while open */
} hibi_task;

typedef struct {
    char id[16];
    char project[16];
    char title[128];
    char body[2048];
    char tags[160];       /* comma separated */
    int pinned;
    double updated;
} hibi_note;

typedef struct {
    char id[16];
    char project[16];
    int seconds;
    char date[12];        /* YYYY-MM-DD */
    double at;
} hibi_worklog;

typedef struct {
    hibi_project projects[MAX_PROJECTS];
    int project_count;

    hibi_task tasks[MAX_TASKS];
    int task_count;

    hibi_note notes[MAX_NOTES];
    int note_count;

    hibi_worklog logs[MAX_LOGS];
    int log_count;

    /* settings */
    int theme;            /* CUI_THEME_LIGHT/DARK */
    int accent;           /* cui_accent */
    float work_min, break_min, long_break_min;
    bool sound, auto_break, reduced_motion;

    /* session state */
    char current_project[16];
    int view;             /* 0 dashboard, 1 tasks, 2 notes, 3 pomodoro, 4 settings */
    char task_query[64];
    int task_filter_compact; /* compact kanban: 0 todo 1 doing 2 done 3 all */
    int selected_note;
    char note_query[64];

    /* pomodoro runtime (not persisted) */
    int pom_phase;        /* 0 idle, 1 work, 2 short break, 3 long break */
    bool pom_running;
    double pom_end_ms;
    double pom_remaining_ms;
    int pom_cycles;

    /* dialogs */
    bool palette;
    bool show_new_workspace;
    bool show_rename_workspace;
    bool show_delete_workspace;
    bool show_task_editor;
    int edit_task;        /* index into tasks */
    int edit_task_col;    /* working copy of the column */
    int edit_task_prio;   /* working copy: 0 low 1 medium 2 high 3 urgent */
    bool edit_task_milestone;
    bool show_delete_note;
    bool show_delete_task;
    bool show_clear_data;
    char draft[160];      /* generic input for the small dialogs */
    bool show_nav;        /* compact navigation sheet */
    char qa[192];         /* quick-add field */
    char edit_title[160], edit_desc[256], edit_due[12], edit_mlabel[64];
    char pending_delete_task[16];
    char pending_delete_note[16];
    float notes_split;
    bool one_pane_list;   /* phone layout: show the list instead of the editor */
    int menu_project;     /* project the workspace context menu is about */
} app_state;

static const int pom_cycles_per_long = 4;

static unsigned long id_counter;

static void new_id(char out[16]) {
    uint64_t t = (uint64_t)now_ms();
    snprintf(out, 16, "%07llx%06lx", (unsigned long long)(t & 0x0fffffffffffffull), (unsigned long)(id_counter++));
}

static void today_str(char out[16]) {
    time_t t = time(NULL);
    struct tm v;
    localtime_r(&t, &v);
    strftime(out, 16, "%Y-%m-%d", &v);
}

static void date_str_days_ago(int days, char out[16]) {
    time_t t = time(NULL) - (time_t)days * 86400;
    struct tm v;
    localtime_r(&t, &v);
    strftime(out, 16, "%Y-%m-%d", &v);
}

static time_t start_of_week(void) {   /* local Monday 00:00 */
    time_t t = time(NULL);
    struct tm v;
    localtime_r(&t, &v);
    int wd = (v.tm_wday + 6) % 7;     /* Monday = 0 */
    v.tm_hour = 0; v.tm_min = 0; v.tm_sec = 0; v.tm_isdst = -1;
    time_t midnight = mktime(&v);
    if (midnight == (time_t)-1) midnight = t - wd * 86400;
    return midnight - (time_t)wd * 86400;
}

static int project_index(const app_state *a, const char *id) {
    for (int i = 0; i < a->project_count; i++)
        if (strncmp(a->projects[i].id, id, 16) == 0) return i;
    return -1;
}
static int current_project_index(const app_state *a) {
    int i = project_index(a, a->current_project);
    return i >= 0 ? i : 0;
}
static hibi_project *current_project(app_state *a) {
    int i = current_project_index(a);
    return i >= 0 && a->project_count ? &a->projects[i] : NULL;
}
static bool in_current_project(const app_state *a, const char *project_id) {
    return a->project_count == 0 || strncmp(a->current_project, project_id, 16) == 0;
}

/* --- serialization -------------------------------------------------------- */

/* Serializes the whole state into `out` (NUL-terminated). Returns the blob size. */
static size_t build_blob(const app_state *a, char *out, size_t cap) {
    memset(out, 0, cap);
    size_t pos = 0;
    if (!sb_add(out, cap, &pos, "v|1\n")) return 0;

    sb_addf(out, cap, &pos, "s|theme|%d\n", a->theme);
    sb_addf(out, cap, &pos, "s|accent|%d\n", a->accent);
    sb_addf(out, cap, &pos, "s|work_min|%.0f\n", (double)a->work_min);
    sb_addf(out, cap, &pos, "s|break_min|%.0f\n", (double)a->break_min);
    sb_addf(out, cap, &pos, "s|long_break_min|%.0f\n", (double)a->long_break_min);
    sb_addf(out, cap, &pos, "s|sound|%d\n", a->sound ? 1 : 0);
    sb_addf(out, cap, &pos, "s|auto_break|%d\n", a->auto_break ? 1 : 0);
    sb_addf(out, cap, &pos, "s|reduced_motion|%d\n", a->reduced_motion ? 1 : 0);
    sb_addf(out, cap, &pos, "s|view|%d\n", a->view);
    sb_addf(out, cap, &pos, "s|project|");
    sb_esc(out, cap, &pos, a->current_project);
    sb_add(out, cap, &pos, "\n");

    for (int i = 0; i < a->project_count; i++) {
        const hibi_project *p = &a->projects[i];
        sb_addf(out, cap, &pos, "p|%s|", p->id);
        sb_esc(out, cap, &pos, p->name);
        sb_addf(out, cap, &pos, "|%llu\n", (unsigned long long)p->created);
    }
    for (int i = 0; i < a->task_count; i++) {
        const hibi_task *t = &a->tasks[i];
        sb_addf(out, cap, &pos, "t|%s|%s|%llu|%llu|%d|%d|%d|%s|%s|", t->id, t->project,
                (unsigned long long)t->created, (unsigned long long)t->completed_at,
                t->col, t->progress, t->milestone, t->priority, t->due);
        sb_esc(out, cap, &pos, t->tags);
        sb_add(out, cap, &pos, "|");
        sb_esc(out, cap, &pos, t->milestone_label);
        sb_add(out, cap, &pos, "|");
        sb_esc(out, cap, &pos, t->title);
        sb_add(out, cap, &pos, "|");
        sb_esc(out, cap, &pos, t->desc);
        sb_add(out, cap, &pos, "\n");
    }
    for (int i = 0; i < a->note_count; i++) {
        const hibi_note *n = &a->notes[i];
        sb_addf(out, cap, &pos, "n|%s|%s|%llu|%d|", n->id, n->project,
                (unsigned long long)n->updated, n->pinned);
        sb_esc(out, cap, &pos, n->tags);
        sb_add(out, cap, &pos, "|");
        sb_esc(out, cap, &pos, n->title);
        sb_add(out, cap, &pos, "|");
        sb_esc(out, cap, &pos, n->body);
        sb_add(out, cap, &pos, "\n");
    }
    for (int i = 0; i < a->log_count; i++) {
        const hibi_worklog *l = &a->logs[i];
        sb_addf(out, cap, &pos, "w|%s|%s|%d|%s|%llu\n", l->id, l->project, l->seconds, l->date,
                (unsigned long long)l->at);
    }
    return pos;
}

static void save_state(const app_state *a) {
    static char out[BLOB_CAP];
    build_blob(a, out, sizeof out);
    js_storage_save(STORAGE_KEY, out);
}

static void default_state(app_state *a) {
    memset(a, 0, sizeof *a);
    a->theme = CUI_THEME_DARK;
    a->accent = CUI_ACCENT_VIOLET;
    a->work_min = 25;
    a->break_min = 5;
    a->long_break_min = 15;
    a->sound = true;
    a->auto_break = true;
    a->reduced_motion = false;
    a->selected_note = -1;
    a->edit_task = -1;
    a->view = 0;
    a->notes_split = 0.34f;
    a->one_pane_list = true;

    char id[16];
    new_id(id);
    hibi_project *p = &a->projects[0];
    memset(p, 0, sizeof *p);
    memcpy(p->id, id, sizeof id);
    snprintf(p->name, sizeof p->name, "Personal");
    p->created = (double)time(NULL);
    a->project_count = 1;
    memcpy(a->current_project, p->id, sizeof p->id);
}

static void load_state(app_state *a) {
    /* two-step: query the size, then fill the buffer */
    int need = js_storage_load(STORAGE_KEY, NULL, 0);
    if (need <= 0) { default_state(a); return; }
    char *buf = malloc((size_t)need + 1);
    if (!buf) { default_state(a); return; }
    int got = js_storage_load(STORAGE_KEY, buf, need);
    if (got <= 0) { free(buf); default_state(a); return; }
    buf[got] = 0;

    default_state(a);          /* seeds Personal; overwritten if the blob has projects */
    a->project_count = 0;      /* real projects come from the blob */
    a->task_count = 0;
    a->note_count = 0;
    a->log_count = 0;
    a->current_project[0] = 0;

    char *cursor = buf;
    while (*cursor) {
        char *line = cursor;
        char *nl = strchr(cursor, '\n');
        if (nl) { *nl = 0; cursor = nl + 1; } else cursor = cursor + strlen(cursor);
        if (!*line) continue;
        char kind = line[0];
        if (line[1] != '|') continue;
        char *f[24];
        char *rest = line + 2;
        int nf = split_line(rest, f, 24);
        if (kind == 's' && nf >= 2) {
            const char *key = f[0], *val = f[1];
            if (!strcmp(key, "theme")) a->theme = atoi(val);
            else if (!strcmp(key, "accent")) a->accent = atoi(val);
            else if (!strcmp(key, "work_min")) a->work_min = (float)atof(val);
            else if (!strcmp(key, "break_min")) a->break_min = (float)atof(val);
            else if (!strcmp(key, "long_break_min")) a->long_break_min = (float)atof(val);
            else if (!strcmp(key, "sound")) a->sound = atoi(val) != 0;
            else if (!strcmp(key, "auto_break")) a->auto_break = atoi(val) != 0;
            else if (!strcmp(key, "reduced_motion")) a->reduced_motion = atoi(val) != 0;
            else if (!strcmp(key, "view")) a->view = atoi(val);
            else if (!strcmp(key, "project")) snprintf(a->current_project, sizeof a->current_project, "%s", val);
        } else if (kind == 'p' && nf >= 3 && a->project_count < MAX_PROJECTS) {
            hibi_project *p = &a->projects[a->project_count++];
            memset(p, 0, sizeof *p);
            snprintf(p->id, sizeof p->id, "%s", f[0]);
            snprintf(p->name, sizeof p->name, "%s", f[1]);
            p->created = atof(f[2]);
        } else if (kind == 't' && nf >= 13 && a->task_count < MAX_TASKS) {
            hibi_task *t = &a->tasks[a->task_count++];
            memset(t, 0, sizeof *t);
            snprintf(t->id, sizeof t->id, "%s", f[0]);
            snprintf(t->project, sizeof t->project, "%s", f[1]);
            t->created = atof(f[2]);
            t->completed_at = atof(f[3]);
            t->col = atoi(f[4]);
            t->progress = atoi(f[5]);
            t->milestone = atoi(f[6]);
            snprintf(t->priority, sizeof t->priority, "%s", f[7]);
            snprintf(t->due, sizeof t->due, "%s", f[8]);
            snprintf(t->tags, sizeof t->tags, "%s", f[9]);
            snprintf(t->milestone_label, sizeof t->milestone_label, "%s", f[10]);
            snprintf(t->title, sizeof t->title, "%s", f[11]);
            snprintf(t->desc, sizeof t->desc, "%s", nf >= 13 ? f[12] : "");
        } else if (kind == 'n' && nf >= 7 && a->note_count < MAX_NOTES) {
            hibi_note *n = &a->notes[a->note_count++];
            memset(n, 0, sizeof *n);
            snprintf(n->id, sizeof n->id, "%s", f[0]);
            snprintf(n->project, sizeof n->project, "%s", f[1]);
            n->updated = atof(f[2]);
            n->pinned = atoi(f[3]);
            snprintf(n->tags, sizeof n->tags, "%s", f[4]);
            snprintf(n->title, sizeof n->title, "%s", f[5]);
            snprintf(n->body, sizeof n->body, "%s", f[6]);
        } else if (kind == 'w' && nf >= 5 && a->log_count < MAX_LOGS) {
            hibi_worklog *l = &a->logs[a->log_count++];
            memset(l, 0, sizeof *l);
            snprintf(l->id, sizeof l->id, "%s", f[0]);
            snprintf(l->project, sizeof l->project, "%s", f[1]);
            l->seconds = atoi(f[2]);
            snprintf(l->date, sizeof l->date, "%s", f[3]);
            l->at = atof(f[4]);
        }
    }
    free(buf);

    if (a->project_count == 0) {
        default_state(a);
        return;
    }
    if (a->current_project[0] == 0 || project_index(a, a->current_project) < 0)
        memcpy(a->current_project, a->projects[0].id, sizeof a->current_project);
    if (a->view < 0 || a->view > 4) a->view = 0;
    a->selected_note = -1;
    a->pom_phase = 0;
    a->pom_running = false;
    a->pom_remaining_ms = (double)a->work_min * 60000.0;
}

static void add_work_log(app_state *a, int seconds) {
    if (a->log_count >= MAX_LOGS) {
        memmove(&a->logs[0], &a->logs[1], sizeof(hibi_worklog) * (size_t)(MAX_LOGS - 1));
        a->log_count = MAX_LOGS - 1;
    }
    hibi_worklog *l = &a->logs[a->log_count++];
    memset(l, 0, sizeof *l);
    new_id(l->id);
    snprintf(l->project, sizeof l->project, "%s", a->current_project);
    l->seconds = seconds;
    today_str(l->date);
    l->at = (double)time(NULL);
}

/* ------------------------------------------------------------------------ */
/* Task helpers + quick-add grammar                                          */
/* ------------------------------------------------------------------------ */

static const char *task_priority(const hibi_task *t) { return t->priority[0] ? t->priority : "medium"; }

static cui_tone prio_tone(const char *p) {
    if (!strcmp(p, "urgent")) return CUI_TONE_DANGER;
    if (!strcmp(p, "high")) return CUI_TONE_WARNING;
    if (!strcmp(p, "medium")) return CUI_TONE_INFO;
    return CUI_TONE_NEUTRAL;
}
static const char *prio_label(const char *p) {
    if (!strcmp(p, "urgent")) return "Urgent";
    if (!strcmp(p, "high")) return "High";
    if (!strcmp(p, "low")) return "Low";
    return "Medium";
}
static int prio_index(const char *p) {
    if (!strcmp(p, "low")) return 0;
    if (!strcmp(p, "high")) return 2;
    if (!strcmp(p, "urgent")) return 3;
    return 1;
}
static const char *prio_from_index(int i) {
    static const char *map[] = { "low", "medium", "high", "urgent" };
    return map[i < 0 || i > 3 ? 1 : i];
}
static const char *column_name(int col) {
    static const char *names[] = { "Todo", "In progress", "Done" };
    return names[col < 0 || col > 2 ? 0 : col];
}

static int count_open_tasks(const app_state *a, const char *project) {
    int open = 0;
    for (int i = 0; i < a->task_count; i++) {
        const hibi_task *t = &a->tasks[i];
        if (strncmp(t->project, project, 16)) continue;
        if (t->col != COL_DONE) open++;
    }
    return open;
}

static bool add_task_parsed(app_state *a, const char *line, const char *default_project);

/* quick-add: "Buy milk !high #home tomorrow" — deterministic, no NLP. */
typedef struct {
    char title[160];
    char tags[160];
    char priority[8];
    char due[12];
} quick_add;

static bool is_tag_char(int c) { return isalnum(c) || c == '_' || c == '-' || c == '/'; }

static const char *weekday_names[] = { "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday" };

static void quick_add_parse(const char *input, quick_add *out) {
    memset(out, 0, sizeof *out);
    snprintf(out->priority, sizeof out->priority, "medium");

    char text[512];
    snprintf(text, sizeof text, "%s", input);

    /* tags: (^|\s)#([\w/-]+) */
    {
        char *p = text, *w = text;
        char tags[160]; tags[0] = 0;
        while (*p) {
            if (*p == '#' && (p == text || isspace((unsigned char)p[-1]))) {
                char buf[64]; int n = 0;
                const char *s = p + 1;
                while (*s && is_tag_char((unsigned char)*s) && n < (int)sizeof buf - 1) buf[n++] = *s++;
                if (n > 0) {
                    buf[n] = 0;
                    if (tags[0]) strncat(tags, ",", sizeof tags - strlen(tags) - 1);
                    if (strlen(tags) + n + 1 < sizeof tags) strncat(tags, buf, sizeof tags - strlen(tags) - 1);
                    p = (char *)s;
                    continue;
                }
            }
            *w++ = *p++;
        }
        *w = 0;
        snprintf(out->tags, sizeof out->tags, "%s", tags);
    }

    /* priority: (^|\s)!(low|medium|high|urgent)\b */
    {
        char *p = text, *w = text;
        while (*p) {
            if (*p == '!' && (p == text || isspace((unsigned char)p[-1]))) {
                char buf[16]; int n = 0;
                const char *s = p + 1;
                while (*s && isalpha((unsigned char)*s) && n < (int)sizeof buf - 1) buf[n++] = (char)tolower((unsigned char)*s++);
                buf[n] = 0;
                if (!strcmp(buf, "low") || !strcmp(buf, "medium") || !strcmp(buf, "high") || !strcmp(buf, "urgent")) {
                    snprintf(out->priority, sizeof out->priority, "%s", buf);
                    p = (char *)s;
                    continue;
                }
            }
            *w++ = *p++;
        }
        *w = 0;
    }

    /* due: today, tomorrow, next <weekday>, YYYY-MM-DD */
    {
        static const char *due_tokens[] = { "today", "tomorrow" };
        char lower[512];
        snprintf(lower, sizeof lower, "%s", text);
        for (size_t i = 0; i < strlen(lower); i++) lower[i] = (char)tolower((unsigned char)lower[i]);

        time_t now = time(NULL);
        struct tm v;
        localtime_r(&now, &v);

        for (int i = 0; i < 2; i++) {
            char *hit = strstr(lower, due_tokens[i]);
            while (hit) {
                bool start_ok = (hit == lower || isspace((unsigned char)hit[-1]));
                bool end_ok = !isalpha((unsigned char)hit[strlen(due_tokens[i])]);
                if (start_ok && end_ok) {
                    time_t t = now + (i == 1 ? 86400 : 0);
                    struct tm d; localtime_r(&t, &d);
                    strftime(out->due, sizeof out->due, "%Y-%m-%d", &d);
                    /* remove token from text */
                    memmove(text + (hit - lower), text + (hit - lower) + strlen(due_tokens[i]), strlen(text + (hit - lower) + strlen(due_tokens[i])) + 1);
                    snprintf(lower, sizeof lower, "%s", text);
                    for (size_t k = 0; k < strlen(lower); k++) lower[k] = (char)tolower((unsigned char)lower[k]);
                    break;
                }
                hit = strstr(hit + 1, due_tokens[i]);
            }
        }
        /* next <weekday> */
        for (int wd = 0; wd < 7; wd++) {
            char token[24];
            snprintf(token, sizeof token, "next %s", weekday_names[wd]);
            char *hit = strstr(lower, token);
            if (hit && (hit == lower || isspace((unsigned char)hit[-1])) && !isalpha((unsigned char)hit[strlen(token)])) {
                int today_wd = (v.tm_wday + 6) % 7;   /* Monday = 0 */
                int delta = (wd - today_wd + 7) % 7;
                if (delta == 0) delta = 7;
                time_t t = now + (time_t)delta * 86400;
                struct tm d; localtime_r(&t, &d);
                strftime(out->due, sizeof out->due, "%Y-%m-%d", &d);
                memmove(text + (hit - lower), text + (hit - lower) + strlen(token), strlen(text + (hit - lower) + strlen(token)) + 1);
                snprintf(lower, sizeof lower, "%s", text);
                break;
            }
        }
        /* bare date */
        if (!out->due[0]) {
            for (int i = 0; i + 10 <= (int)strlen(lower); i++) {
                if (isdigit((unsigned char)lower[i]) && (i == 0 || isspace((unsigned char)lower[i - 1]))) {
                    char cand[11];
                    memcpy(cand, lower + i, 10);
                    cand[10] = 0;
                    bool ok = isdigit((unsigned char)cand[0]) && isdigit((unsigned char)cand[1]) && isdigit((unsigned char)cand[2]) && isdigit((unsigned char)cand[3])
                        && cand[4] == '-' && isdigit((unsigned char)cand[5]) && isdigit((unsigned char)cand[6])
                        && cand[7] == '-' && isdigit((unsigned char)cand[8]) && isdigit((unsigned char)cand[9]);
                    if (ok && !isdigit((unsigned char)lower[i + 10])) {
                        int m = atoi(cand + 5), d = atoi(cand + 8);
                        if (m >= 1 && m <= 12 && d >= 1 && d <= 31) {
                            snprintf(out->due, sizeof out->due, "%s", cand);
                            memmove(text + i, text + i + 10, strlen(text + i + 10) + 1);
                            break;
                        }
                    }
                }
            }
        }
    }

    /* collapse whitespace into the title */
    {
        char *p = text;
        char *w = out->title;
        size_t cap = sizeof out->title, n = 0;
        bool last_space = true;
        while (*p && n + 1 < cap) {
            if (isspace((unsigned char)*p)) { if (!last_space) { *w++ = ' '; n++; } last_space = true; p++; continue; }
            *w++ = *p++; n++; last_space = false;
        }
        if (n > 0 && w[-1] == ' ') w--;
        *w = 0;
    }
}

/* add a task from the quick-add line; returns true when a task was created */
static bool add_task_parsed(app_state *a, const char *line, const char *default_project) {
    quick_add q;
    quick_add_parse(line, &q);
    if (!q.title[0]) return false;
    const char *proj = default_project && default_project[0] ? default_project : a->current_project;
    if (a->task_count >= MAX_TASKS) return false;
    hibi_task *t = &a->tasks[a->task_count++];
    memset(t, 0, sizeof *t);
    new_id(t->id);
    snprintf(t->project, sizeof t->project, "%s", proj);
    snprintf(t->title, sizeof t->title, "%s", q.title);
    snprintf(t->priority, sizeof t->priority, "%s", q.priority);
    snprintf(t->due, sizeof t->due, "%s", q.due);
    snprintf(t->tags, sizeof t->tags, "%s", q.tags);
    t->col = COL_TODO;
    t->created = (double)time(NULL);
    save_state(a);
    return true;
}

static int find_task(const app_state *a, const char *id) {
    for (int i = 0; i < a->task_count; i++) if (!strcmp(a->tasks[i].id, id)) return i;
    return -1;
}

static void delete_task(app_state *a, int index) {
    if (index < 0 || index >= a->task_count) return;
    memmove(&a->tasks[index], &a->tasks[index + 1], sizeof(hibi_task) * (size_t)(a->task_count - index - 1));
    a->task_count--;
}

static bool task_matches_query(const hibi_task *t, const char *query) {
    if (!query[0]) return true;
    char hay[400], needle[64];
    snprintf(hay, sizeof hay, "%s %s %s %s", t->title, t->desc, t->tags, t->due);
    snprintf(needle, sizeof needle, "%s", query);
    for (char *p = hay; *p; p++) *p = (char)tolower((unsigned char)*p);
    for (char *p = needle; *p; p++) *p = (char)tolower((unsigned char)*p);
    return strstr(hay, needle) != NULL;
}

/* ------------------------------------------------------------------------ */
/* Note helpers + stats                                                      */
/* ------------------------------------------------------------------------ */

static bool note_matches_query(const hibi_note *n, const char *query) {
    if (!query[0]) return true;
    char hay[2400], needle[64];
    snprintf(hay, sizeof hay, "%s %s %s", n->title, n->body, n->tags);
    snprintf(needle, sizeof needle, "%s", query);
    for (char *p = hay; *p; p++) *p = (char)tolower((unsigned char)*p);
    for (char *p = needle; *p; p++) *p = (char)tolower((unsigned char)*p);
    return strstr(hay, needle) != NULL;
}

static int add_note(app_state *a, const char *project) {
    if (a->note_count >= MAX_NOTES) return -1;
    hibi_note *n = &a->notes[a->note_count];
    memset(n, 0, sizeof *n);
    new_id(n->id);
    snprintf(n->project, sizeof n->project, "%s", project && project[0] ? project : a->current_project);
    snprintf(n->title, sizeof n->title, "Untitled");
    n->updated = (double)time(NULL);
    a->note_count++;
    return a->note_count - 1;
}

static void delete_note(app_state *a, int index) {
    if (index < 0 || index >= a->note_count) return;
    memmove(&a->notes[index], &a->notes[index + 1], sizeof(hibi_note) * (size_t)(a->note_count - index - 1));
    a->note_count--;
    if (a->selected_note >= a->note_count) a->selected_note = a->note_count - 1;
}

/* focus seconds per day for the last `days` days; out[0] is today-... actually out[days-1] is today */
static void focus_series(const app_state *a, int days, float *out) {
    memset(out, 0, sizeof(float) * (size_t)days);
    for (int d = 0; d < days; d++) {
        char ds[16];
        date_str_days_ago(days - 1 - d, ds);
        float sum = 0;
        for (int i = 0; i < a->log_count; i++) {
            const hibi_worklog *l = &a->logs[i];
            if (strncmp(l->project, a->current_project, 16) || strcmp(l->date, ds)) continue;
            sum += (float)l->seconds;
        }
        out[d] = sum / 60.0f;   /* minutes */
    }
}

static float focus_today_minutes(const app_state *a) {
    char ds[16];
    today_str(ds);
    float sum = 0;
    for (int i = 0; i < a->log_count; i++) {
        const hibi_worklog *l = &a->logs[i];
        if (!strncmp(l->project, a->current_project, 16) && !strcmp(l->date, ds)) sum += (float)l->seconds;
    }
    return sum / 60.0f;
}

static int sessions_today(const app_state *a) {
    char ds[16];
    today_str(ds);
    int n = 0;
    for (int i = 0; i < a->log_count; i++) {
        const hibi_worklog *l = &a->logs[i];
        if (!strncmp(l->project, a->current_project, 16) && !strcmp(l->date, ds)) n++;
    }
    return n;
}

static int done_this_week(const app_state *a) {
    time_t week0 = start_of_week();
    int n = 0;
    for (int i = 0; i < a->task_count; i++) {
        const hibi_task *t = &a->tasks[i];
        if (strncmp(t->project, a->current_project, 16)) continue;
        if (t->col == COL_DONE && t->completed_at >= (double)week0) n++;
    }
    return n;
}

static int open_tasks(const app_state *a) {
    int n = 0;
    for (int i = 0; i < a->task_count; i++) {
        const hibi_task *t = &a->tasks[i];
        if (!strncmp(t->project, a->current_project, 16) && t->col != COL_DONE) n++;
    }
    return n;
}

static int notes_count(const app_state *a) {
    int n = 0;
    for (int i = 0; i < a->note_count; i++) if (!strncmp(a->notes[i].project, a->current_project, 16)) n++;
    return n;
}

/* ------------------------------------------------------------------------ */
/* Pomodoro engine (state machine; no UI here)                               */
/* ------------------------------------------------------------------------ */

#define POM_IDLE 0
#define POM_WORK 1
#define POM_SHORT_BREAK 2
#define POM_LONG_BREAK 3

static double phase_duration_ms(const app_state *a, int phase) {
    if (phase == POM_WORK) return (double)a->work_min * 60000.0;
    if (phase == POM_SHORT_BREAK) return (double)a->break_min * 60000.0;
    if (phase == POM_LONG_BREAK) return (double)a->long_break_min * 60000.0;
    return (double)a->work_min * 60000.0;
}
static const char *phase_name(int phase) {
    switch (phase) {
    case POM_WORK: return "Focus";
    case POM_SHORT_BREAK: return "Short break";
    case POM_LONG_BREAK: return "Long break";
    default: return "Ready";
    }
}
static cui_tone phase_tone(int phase) {
    return phase == POM_WORK ? CUI_TONE_ACCENT : (phase == POM_IDLE ? CUI_TONE_NEUTRAL : CUI_TONE_SUCCESS);
}

static void pom_start(app_state *a) {
    if (a->pom_running) return;
    if (a->pom_phase == POM_IDLE) {
        a->pom_phase = POM_WORK;
        a->pom_remaining_ms = phase_duration_ms(a, POM_WORK);
    }
    if (a->pom_remaining_ms <= 0.0) a->pom_remaining_ms = phase_duration_ms(a, a->pom_phase);
    a->pom_end_ms = now_ms() + a->pom_remaining_ms;
    a->pom_running = true;
}

static void pom_pause(app_state *a) {
    if (!a->pom_running) return;
    a->pom_remaining_ms = a->pom_end_ms - now_ms();
    if (a->pom_remaining_ms < 0.0) a->pom_remaining_ms = 0.0;
    a->pom_running = false;
}

static void pom_reset(app_state *a) {
    a->pom_running = false;
    a->pom_phase = POM_IDLE;
    a->pom_remaining_ms = (double)a->work_min * 60000.0;
}

/* Advance the phase machine. `completed` = the timer ran to zero; else skipped. */
static void pom_advance(cui_ctx *ui, app_state *a, bool completed, bool via_skip) {
    (void)via_skip;
    if (a->pom_phase == POM_WORK) {
        if (completed) {
            add_work_log(a, (int)(a->work_min * 60.0f));
            if (a->sound) js_beep(660, 220);
            a->pom_cycles++;
        }
        int next = (a->pom_cycles % pom_cycles_per_long == 0) ? POM_LONG_BREAK : POM_SHORT_BREAK;
        if (completed && a->auto_break) {
            a->pom_phase = next;
            a->pom_remaining_ms = phase_duration_ms(a, next);
            a->pom_end_ms = now_ms() + a->pom_remaining_ms;
            a->pom_running = true;
            cui_toast(ui, "Focus session complete", .description = next == POM_LONG_BREAK ? "Long break started. Step away from the screen." : "Break started. Stretch a little.", .tone = CUI_TONE_SUCCESS);
        } else {
            if (completed) cui_toast(ui, "Focus session complete", .description = "Break manually when you are ready.", .tone = CUI_TONE_SUCCESS);
            a->pom_phase = POM_IDLE;
            a->pom_running = false;
            a->pom_remaining_ms = (double)a->work_min * 60000.0;
        }
    } else if (a->pom_phase == POM_SHORT_BREAK || a->pom_phase == POM_LONG_BREAK) {
        if (completed && a->sound) js_beep(880, 260);
        if (completed) cui_toast(ui, "Break over", .description = "Ready for another focus session?", .tone = CUI_TONE_INFO);
        a->pom_phase = POM_IDLE;
        a->pom_running = false;
        a->pom_remaining_ms = (double)a->work_min * 60000.0;
    } else {
        a->pom_running = false;
    }
    save_state(a);
}

/* ------------------------------------------------------------------------ */
/* Dashboard view                                                            */
/* ------------------------------------------------------------------------ */

static void greeting_line(char *out, size_t cap) {
    time_t t = time(NULL);
    struct tm v;
    localtime_r(&t, &v);
    const char *part = v.tm_hour < 5 ? "Good night" : v.tm_hour < 12 ? "Good morning" : v.tm_hour < 18 ? "Good afternoon" : "Good evening";
    snprintf(out, cap, "%s", part);
}

static void date_line(char *out, size_t cap) {
    time_t t = time(NULL);
    struct tm v;
    localtime_r(&t, &v);
    strftime(out, cap, "%A, %B %d", &v);
}

static const char *months_short[] = { "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec" };

static void due_short(const char *iso, char *out, size_t cap) {
    if (!iso || !iso[0]) { out[0] = 0; return; }
    int m = atoi(iso + 5);
    int d = atoi(iso + 8);
    if (m >= 1 && m <= 12) snprintf(out, cap, "%s %d", months_short[m - 1], d);
    else snprintf(out, cap, "%s", iso);
}

static bool due_overdue(const char *iso, const char *today) {
    return iso[0] && today[0] && strcmp(iso, today) < 0;
}

static void focus_chart_labels(int days, char out[][10]) {
    for (int i = 0; i < days; i++) {
        char ds[16];
        date_str_days_ago(days - 1 - i, ds);
        int d = atoi(ds + 8);
        /* label every other day to avoid overlap */
        if (i % 2 == 0) snprintf(out[i], 10, "%d", d);
        else out[i][0] = 0;
    }
}

static void view_dashboard(cui_ctx *ui, app_state *a) {
    float focus14[14];
    focus_series(a, 14, focus14);
    float today_min = focus_today_minutes(a);
    int sessions = sessions_today(a);
    int done_week = done_this_week(a);
    int open_n = open_tasks(a);
    int notes_n = notes_count(a);
    char open_s[16], done_s[16], focus_s[32], notes_s[16], sessions_s[16];
    snprintf(open_s, sizeof open_s, "%d", open_n);
    snprintf(done_s, sizeof done_s, "%d", done_week);
    snprintf(focus_s, sizeof focus_s, "%.0f min", (double)today_min);
    snprintf(notes_s, sizeof notes_s, "%d", notes_n);
    snprintf(sessions_s, sizeof sessions_s, "%d", sessions);

    cui_scroll(ui, .id = "dashboard", .width = CUI_FILL, .height = CUI_FILL, .pad = 28, .gap = 20, .fade_edges = true) {
        cui_row(ui, .gap = 12, .wrap = true, .width = CUI_FILL, .align = CUI_ALIGN_END) {
            cui_column(ui, .gap = 2, .width = CUI_GROW(1), .min_width = 240) {
                char greet[64], dateline[96];
                greeting_line(greet, sizeof greet);
                date_line(dateline, sizeof dateline);
                cui_heading(ui, greet, 2);
                cui_secondary(ui, dateline);
            }
            if (cui_button(ui, a->pom_running ? "Focus running" : "Start focus", .icon = a->pom_running ? CUI_ICON_CLOCK : CUI_ICON_PLAY, .variant = CUI_BUTTON_PRIMARY)) {
                a->view = 3;
                if (!a->pom_running) pom_start(a);
            }
        }

        /* KPI strip */
        cui_row(ui, .gap = 12, .wrap = true, .width = CUI_FILL) {
            cui_metric(ui, "Open tasks", open_s, .icon = CUI_ICON_LIST_CHECKS, .width = CUI_GROW(1));
            cui_metric(ui, "Done this week", done_s, .icon = CUI_ICON_CIRCLE_CHECK, .width = CUI_GROW(1));
            cui_metric(ui, "Focus today", focus_s, .icon = CUI_ICON_CLOCK, .width = CUI_GROW(1),
                       .spark = focus14, .spark_count = 14);
            cui_metric(ui, "Notes", notes_s, .icon = CUI_ICON_NOTEBOOK_PEN, .width = CUI_GROW(1));
        }

        cui_row(ui, .gap = 16, .wrap = true, .width = CUI_FILL, .align = CUI_ALIGN_STRETCH) {
            /* focus minutes, last 14 days */
            cui_card(ui, .gap = 12, .width = CUI_GROW(3), .min_width = 320) {
                cui_row(ui) {
                    cui_column(ui, .gap = 2, .width = CUI_FILL) {
                        cui_label(ui, "Focus minutes");
                        cui_text(ui, "Completed Pomodoro sessions, last 14 days", .size = 12, .color = CUI_COLOR_TEXT_SECONDARY);
                    }
                    char today_badge[16];
                    snprintf(today_badge, sizeof today_badge, "%d today", sessions);
                    cui_badge(ui, today_badge, .tone = CUI_TONE_NEUTRAL);
                }
                char labels[14][10];
                focus_chart_labels(14, labels);
                const char *label_ptrs[14];
                for (int i = 0; i < 14; i++) label_ptrs[i] = labels[i];
                cui_series series[] = { { "Focus (min)", focus14, 14, { 0 } } };
                cui_bar_chart(ui, "focus14", series, 1, .labels = label_ptrs, .label_count = 14, .height = 210, .format = "%.0f", .no_legend = true);
            }

            /* next milestone */
            cui_card(ui, .gap = 12, .width = CUI_GROW(2), .min_width = 260) {
                cui_row(ui) {
                    cui_label(ui, "Next milestone");
                    cui_spacer(ui);
                    cui_icon(ui, CUI_ICON_FLAG, 16, CUI_COLOR_ACCENT);
                }
                int best = -1;
                char today[16]; today_str(today);
                for (int i = 0; i < a->task_count; i++) {
                    hibi_task *t = &a->tasks[i];
                    if (!strncmp(t->project, a->current_project, 16) && t->milestone && t->col != COL_DONE) {
                        if (best < 0) { best = i; continue; }
                        bool t_has = t->due[0] != 0, b_has = a->tasks[best].due[0] != 0;
                        if (t_has && (!b_has || strcmp(t->due, a->tasks[best].due) < 0)) best = i;
                    }
                }
                if (best >= 0) {
                    hibi_task *t = &a->tasks[best];
                    if (t->milestone_label[0]) cui_badge(ui, t->milestone_label, .tone = CUI_TONE_ACCENT);
                    cui_text(ui, t->title, .font = CUI_FONT_MEDIUM, .line_height = 1.35f);
                    if (t->due[0]) {
                        char ds[32], short_d[16];
                        due_short(t->due, short_d, sizeof short_d);
                        snprintf(ds, sizeof ds, "Due %s", short_d);
                        cui_row(ui, .gap = 6, .align = CUI_ALIGN_CENTER) {
                            cui_icon(ui, CUI_ICON_CALENDAR, 13, CUI_COLOR_TEXT_MUTED);
                            cui_text(ui, ds, .size = 13, .color = due_overdue(t->due, today) ? CUI_COLOR_DANGER : CUI_COLOR_TEXT_SECONDARY);
                        }
                    }
                    cui_spacer(ui);
                    cui_row(ui, .gap = 8, .align = CUI_ALIGN_CENTER) {
                        cui_text(ui, "Progress", .size = 12, .color = CUI_COLOR_TEXT_SECONDARY, .width = CUI_FILL);
                        cui_textf(ui, "%d%%", t->progress);
                    }
                    cui_progress(ui, (float)t->progress / 100.0f, .height = 6);
                    if (cui_button(ui, "Open board", .variant = CUI_BUTTON_GHOST, .size = CUI_SIZE_SM, .icon_right = CUI_ICON_ARROW_RIGHT))
                        a->view = 1;
                } else {
                    cui_spacer(ui);
                    cui_secondary(ui, "No open milestone. Flag a task as a milestone in its editor — it will anchor itself here.");
                    if (cui_button(ui, "Go to tasks", .variant = CUI_BUTTON_GHOST, .size = CUI_SIZE_SM, .icon = CUI_ICON_LIST_CHECKS))
                        a->view = 1;
                    cui_spacer(ui);
                }
            }
        }

        /* recent focus sessions */
        cui_card(ui, .gap = 10) {
            cui_row(ui) {
                cui_label(ui, "Recent focus sessions");
                cui_spacer(ui);
                if (cui_button(ui, "Pomodoro", .variant = CUI_BUTTON_GHOST, .size = CUI_SIZE_SM, .icon_right = CUI_ICON_ARROW_RIGHT))
                    a->view = 3;
            }
            int shown = 0;
            for (int i = a->log_count - 1; i >= 0 && shown < 4; i--) {
                const hibi_worklog *l = &a->logs[i];
                if (strncmp(l->project, a->current_project, 16)) continue;
                char title[48];
                snprintf(title, sizeof title, "%d min focus session", l->seconds / 60);
                cui_timeline_item(ui, title, .time = l->date, .icon = CUI_ICON_TARGET, .tone = CUI_TONE_SUCCESS, .last = shown == 3);
                shown++;
            }
            if (shown == 0)
                cui_secondary(ui, "No sessions yet. Press “Start focus” and your first session lands here.");
        }
    }
}

/* ------------------------------------------------------------------------ */
/* Tasks view (kanban board; single-column on narrow windows)                */
/* ------------------------------------------------------------------------ */

static void open_task_editor(app_state *a, int index) {
    if (index < 0 || index >= a->task_count) return;
    hibi_task *t = &a->tasks[index];
    snprintf(a->edit_title, sizeof a->edit_title, "%s", t->title);
    snprintf(a->edit_desc, sizeof a->edit_desc, "%s", t->desc);
    snprintf(a->edit_due, sizeof a->edit_due, "%s", t->due);
    snprintf(a->edit_mlabel, sizeof a->edit_mlabel, "%s", t->milestone_label);
    a->edit_task = index;
    a->edit_task_col = t->col;
    a->edit_task_prio = prio_index(t->priority);
    a->edit_task_milestone = t->milestone != 0;
    a->show_task_editor = true;
}

static int create_empty_task(app_state *a, int col) {
    if (a->task_count >= MAX_TASKS) return -1;
    hibi_task *t = &a->tasks[a->task_count];
    memset(t, 0, sizeof *t);
    new_id(t->id);
    snprintf(t->project, sizeof t->project, "%s", a->current_project);
    snprintf(t->title, sizeof t->title, "New task");
    snprintf(t->priority, sizeof t->priority, "medium");
    t->col = col;
    t->created = (double)time(NULL);
    a->task_count++;
    save_state(a);
    return a->task_count - 1;
}

static void set_task_col(app_state *a, hibi_task *t, int col) {
    t->col = col;
    if (col == COL_DONE) {
        t->completed_at = (double)time(NULL);
        t->progress = 100;
    } else {
        t->completed_at = 0;
        if (t->progress >= 100) t->progress = 0;
    }
    save_state(a);
}

static void task_card(cui_ctx *ui, app_state *a, int index) {
    hibi_task *t = &a->tasks[index];
    cui_push_id_int(ui, index);
    char today[16]; today_str(today);
    cui_card(ui, .gap = 8, .pad = 12) {
        cui_row(ui, .gap = 6, .align = CUI_ALIGN_CENTER) {
            cui_badge(ui, prio_label(t->priority), .tone = prio_tone(t->priority), .dot = true, .size = CUI_SIZE_SM);
            if (t->milestone) cui_icon(ui, CUI_ICON_FLAG, 13, CUI_COLOR_ACCENT);
            if (t->due[0]) {
                char ds[16];
                due_short(t->due, ds, sizeof ds);
                cui_badge(ui, ds, .tone = due_overdue(t->due, today) && t->col != COL_DONE ? CUI_TONE_DANGER : CUI_TONE_NEUTRAL,
                          .icon = CUI_ICON_CALENDAR, .size = CUI_SIZE_SM);
            }
            cui_spacer(ui);
            if (t->col == COL_DONE) cui_icon(ui, CUI_ICON_BADGE_CHECK, 14, CUI_COLOR_SUCCESS);
            cui_menu(ui, "Task actions", .icon = CUI_ICON_ELLIPSIS, .icon_only = true, .variant = CUI_BUTTON_GHOST) {
                if (cui_menu_item(ui, "To do", .icon = CUI_ICON_CIRCLE, .checked = t->col == COL_TODO)) set_task_col(a, t, COL_TODO);
                if (cui_menu_item(ui, "In progress", .icon = CUI_ICON_CLOCK, .checked = t->col == COL_DOING)) set_task_col(a, t, COL_DOING);
                if (cui_menu_item(ui, "Done", .icon = CUI_ICON_CIRCLE_CHECK, .checked = t->col == COL_DONE)) set_task_col(a, t, COL_DONE);
                cui_menu_separator(ui);
                if (cui_menu_item(ui, t->milestone ? "Remove milestone" : "Mark as milestone", .icon = CUI_ICON_FLAG, .checked = t->milestone != 0)) {
                    t->milestone = !t->milestone;
                    save_state(a);
                }
                if (cui_menu_item(ui, "Edit…", .icon = CUI_ICON_SQUARE_PEN)) open_task_editor(a, index);
                cui_menu_separator(ui);
                if (cui_menu_item(ui, "Delete task", .icon = CUI_ICON_TRASH_2, .danger = true)) {
                    snprintf(a->pending_delete_task, sizeof a->pending_delete_task, "%s", t->id);
                    a->show_delete_task = true;
                }
            }
        }
        cui_text(ui, t->title, .font = CUI_FONT_MEDIUM, .line_height = 1.35f);
        if (t->tags[0]) {
            char tags[180];
            snprintf(tags, sizeof tags, "#%s", t->tags);
            for (char *p = tags; *p; p++) if (*p == ',') { *p = ' '; }
            cui_text(ui, tags, .size = 12, .color = CUI_COLOR_TEXT_MUTED, .nowrap = true);
        }
        if (t->col != COL_DONE && t->progress > 0)
            cui_progress(ui, (float)t->progress / 100.0f, .height = 4);
        cui_row(ui, .gap = 2, .align = CUI_ALIGN_CENTER) {
            if (cui_icon_button(ui, CUI_ICON_CHEVRON_LEFT, .size = CUI_SIZE_SM, .tooltip = "Move one column back", .variant = CUI_BUTTON_GHOST, .disabled = t->col == COL_TODO))
                set_task_col(a, t, t->col - 1);
            if (cui_icon_button(ui, CUI_ICON_CHEVRON_RIGHT, .size = CUI_SIZE_SM, .tooltip = t->col == COL_DOING ? "Mark done" : "Move one column forward", .variant = CUI_BUTTON_GHOST, .disabled = t->col == COL_DONE))
                set_task_col(a, t, t->col + 1);
            cui_spacer(ui);
            if (cui_icon_button(ui, CUI_ICON_SQUARE_PEN, .size = CUI_SIZE_SM, .tooltip = "Edit task", .variant = CUI_BUTTON_GHOST))
                open_task_editor(a, index);
            if (cui_icon_button(ui, CUI_ICON_TRASH_2, .size = CUI_SIZE_SM, .tooltip = "Delete task", .variant = CUI_BUTTON_GHOST)) {
                snprintf(a->pending_delete_task, sizeof a->pending_delete_task, "%s", t->id);
                a->show_delete_task = true;
            }
        }
        cui_context_menu(ui, "card-menu") {
            if (cui_menu_item(ui, "To do", .icon = CUI_ICON_CIRCLE, .checked = t->col == COL_TODO)) set_task_col(a, t, COL_TODO);
            if (cui_menu_item(ui, "In progress", .icon = CUI_ICON_CLOCK, .checked = t->col == COL_DOING)) set_task_col(a, t, COL_DOING);
            if (cui_menu_item(ui, "Done", .icon = CUI_ICON_CIRCLE_CHECK, .checked = t->col == COL_DONE)) set_task_col(a, t, COL_DONE);
            cui_menu_separator(ui);
            if (cui_menu_item(ui, t->milestone ? "Remove milestone" : "Mark as milestone", .icon = CUI_ICON_FLAG, .checked = t->milestone != 0)) {
                t->milestone = !t->milestone;
                save_state(a);
            }
            cui_menu_separator(ui);
            if (cui_menu_item(ui, "Delete task", .icon = CUI_ICON_TRASH_2, .danger = true)) {
                snprintf(a->pending_delete_task, sizeof a->pending_delete_task, "%s", t->id);
                a->show_delete_task = true;
            }
        }
    }
    cui_pop_id(ui);
}

static void kanban_column(cui_ctx *ui, app_state *a, int col) {
    char count_s[8];
    int count = 0;
    for (int i = 0; i < a->task_count; i++) {
        hibi_task *t = &a->tasks[i];
        if (!strncmp(t->project, a->current_project, 16) && t->col == col && task_matches_query(t, a->task_query)) count++;
    }
    snprintf(count_s, sizeof count_s, "%d", count);
    char scroll_id[16];
    snprintf(scroll_id, sizeof scroll_id, "col%d", col);

    cui_column(ui, .width = CUI_GROW(1), .min_width = 200, .height = CUI_FILL, .gap = 8) {
        cui_row(ui, .gap = 8, .align = CUI_ALIGN_CENTER, .pad_x = 4, .pad_top = 2) {
            cui_text(ui, column_name(col), .font = CUI_FONT_MEDIUM, .size = 13);
            cui_badge(ui, count_s, .tone = CUI_TONE_NEUTRAL, .size = CUI_SIZE_SM);
            cui_spacer(ui);
            if (cui_icon_button(ui, CUI_ICON_PLUS, .size = CUI_SIZE_SM, .tooltip = "New task in this column", .variant = CUI_BUTTON_GHOST)) {
                int idx = create_empty_task(a, col);
                if (idx >= 0) open_task_editor(a, idx);
            }
        }
        cui_scroll(ui, .id = scroll_id, .gap = 8, .fade_edges = true) {
            int shown = 0;
            for (int i = 0; i < a->task_count; i++) {
                hibi_task *t = &a->tasks[i];
                if (strncmp(t->project, a->current_project, 16) || t->col != col) continue;
                if (!task_matches_query(t, a->task_query)) continue;
                task_card(ui, a, i);
                shown++;
            }
            if (shown == 0)
                cui_text(ui, a->task_query[0] ? "Nothing matches the filter." : "Nothing here yet.", .size = 12, .color = CUI_COLOR_TEXT_MUTED, .width = CUI_FILL);
        }
    }
}

static void view_tasks(cui_ctx *ui, app_state *a) {
    bool compact = cui_viewport_size(ui).x < 900;

    cui_column(ui, .width = CUI_FILL, .height = CUI_FILL) {
        /* header: title, search, quick add */
        cui_column(ui, .pad = compact ? 16 : 28, .pad_bottom = 12, .gap = 12, .width = CUI_FILL) {
            cui_row(ui, .gap = 12, .align = CUI_ALIGN_CENTER) {
                cui_heading(ui, "Tasks", 2);
                cui_spacer(ui);
                cui_search(ui, "task-filter", a->task_query, sizeof a->task_query, .placeholder = "Filter tasks", .size = CUI_SIZE_SM, .width = CUI_PX(compact ? 150 : 240), .clearable = true);
            }
            cui_row(ui, .gap = 8) {
                int typed = cui_input(ui, "quick-add", a->qa, sizeof a->qa, .icon = CUI_ICON_PLUS,
                                      .placeholder = "Quick add — e.g. “Ship release !high #ops friday”", .width = CUI_FILL, .clearable = true);
                bool submit = (typed & CUI_SUBMITTED) != 0;
                if (cui_button(ui, "Add", .variant = CUI_BUTTON_PRIMARY, .disabled = !a->qa[0]) || submit) {
                    if (add_task_parsed(a, a->qa, a->current_project)) {
                        a->qa[0] = 0;
                    } else {
                        cui_toast(ui, "Enter a task title", .tone = CUI_TONE_WARNING);
                    }
                }
            }
            cui_text(ui, "Syntax: #tag · !low !medium !high !urgent · today, tomorrow, next friday, 2026-12-31",
                     .size = 11, .color = CUI_COLOR_TEXT_MUTED, .nowrap = true);
        }

        if (compact) {
            /* single column with a column picker */
            static const char *cols[] = { "Todo", "In progress", "Done", "All" };
            cui_segmented(ui, "col-filter", cols, 4, &a->task_filter_compact, .size = CUI_SIZE_SM, .full_width = true);
            cui_scroll(ui, .id = "tasks-compact", .width = CUI_FILL, .height = CUI_FILL, .pad = 16, .gap = 8) {
                int shown = 0;
                for (int i = 0; i < a->task_count; i++) {
                    hibi_task *t = &a->tasks[i];
                    if (strncmp(t->project, a->current_project, 16)) continue;
                    if (a->task_filter_compact < 3 && t->col != a->task_filter_compact) continue;
                    if (!task_matches_query(t, a->task_query)) continue;
                    task_card(ui, a, i);
                    shown++;
                }
                if (shown == 0) cui_empty_state(ui, "No tasks", .icon = CUI_ICON_LIST_CHECKS,
                                                .description = a->task_query[0] ? "Nothing matches the filter." : "Add one above with the quick-add field.");
            }
        } else {
            cui_row(ui, .gap = 12, .width = CUI_FILL, .height = CUI_FILL, .pad = 12, .pad_top = 0, .align = CUI_ALIGN_STRETCH) {
                kanban_column(ui, a, COL_TODO);
                kanban_column(ui, a, COL_DOING);
                kanban_column(ui, a, COL_DONE);
            }
        }
    }
}

static void task_editor_dialog(cui_ctx *ui, app_state *a) {
    if (a->edit_task < 0 || a->edit_task >= a->task_count) { a->show_task_editor = false; return; }
    static const char *prio_items[] = { "Low", "Medium", "High", "Urgent" };
    static const char *col_items[] = { "Todo", "In progress", "Done" };
    static const char *due_placeholder = "YYYY-MM-DD";

    cui_dialog(ui, "Edit task", &a->show_task_editor, .width = 460) {
        cui_input(ui, "edit-title", a->edit_title, sizeof a->edit_title, .label = "Title", .autofocus = true);
        cui_textarea(ui, "edit-desc", a->edit_desc, sizeof a->edit_desc, .label = "Description", .height = 82);
        cui_row(ui, .gap = 12, .wrap = true) {
            cui_select(ui, "edit-prio", prio_items, 4, &a->edit_task_prio, .label = "Priority", .width = CUI_PX(140));
            cui_select(ui, "edit-col", col_items, 3, &a->edit_task_col, .label = "Column", .width = CUI_PX(150));
            cui_input(ui, "edit-due", a->edit_due, sizeof a->edit_due, .label = "Due", .placeholder = due_placeholder, .icon = CUI_ICON_CALENDAR, .width = CUI_PX(150));
        }
        cui_switch(ui, "Milestone", &a->edit_task_milestone, .description = "Pin this task to the dashboard as a milestone.");
        if (a->edit_task_milestone)
            cui_input(ui, "edit-mlabel", a->edit_mlabel, sizeof a->edit_mlabel, .label = "Milestone label", .placeholder = "e.g. v1.0 launch");

        cui_dialog_footer(ui) {
            if (cui_button(ui, "Delete", .variant = CUI_BUTTON_DANGER, .icon = CUI_ICON_TRASH_2)) {
                snprintf(a->pending_delete_task, sizeof a->pending_delete_task, "%s", a->tasks[a->edit_task].id);
                a->show_task_editor = false;
                a->show_delete_task = true;
            }
            if (cui_button(ui, "Cancel")) a->show_task_editor = false;
            if (cui_button(ui, "Save", .variant = CUI_BUTTON_PRIMARY)) {
                if (!a->edit_title[0]) {
                    cui_toast(ui, "Title cannot be empty", .tone = CUI_TONE_WARNING);
                } else {
                    /* validate the due date, if any */
                    bool due_ok = !a->edit_due[0];
                    if (!due_ok && strlen(a->edit_due) == 10 && a->edit_due[4] == '-' && a->edit_due[7] == '-') {
                        int y = atoi(a->edit_due), m = atoi(a->edit_due + 5), d = atoi(a->edit_due + 8);
                        due_ok = y >= 2000 && y <= 2100 && m >= 1 && m <= 12 && d >= 1 && d <= 31;
                    }
                    if (!due_ok) {
                        cui_toast(ui, "Due must be YYYY-MM-DD", .tone = CUI_TONE_WARNING);
                    } else {
                        hibi_task *t = &a->tasks[a->edit_task];
                        snprintf(t->title, sizeof t->title, "%s", a->edit_title);
                        snprintf(t->desc, sizeof t->desc, "%s", a->edit_desc);
                        snprintf(t->due, sizeof t->due, "%s", a->edit_due);
                        snprintf(t->milestone_label, sizeof t->milestone_label, "%s", a->edit_mlabel);
                        t->milestone = a->edit_task_milestone ? 1 : 0;
                        t->priority[0] = 0;
                        snprintf(t->priority, sizeof t->priority, "%s", prio_from_index(a->edit_task_prio));
                        int new_col = a->edit_task_col;
                        if (new_col != t->col) set_task_col(a, t, new_col);
                        else save_state(a);
                        a->show_task_editor = false;
                        cui_toast(ui, "Task saved", .tone = CUI_TONE_SUCCESS);
                    }
                }
            }
        }
    }
}

/* ------------------------------------------------------------------------ */
/* Notes view                                                                */
/* ------------------------------------------------------------------------ */

/* first line of the body for the list preview, list markers dropped */
static void note_preview(const hibi_note *n, char *out, size_t cap) {
    const char *p = n->body;
    if (!p || !*p) { snprintf(out, cap, "No content"); return; }
    while (*p) {
        while (*p == '\n') p++;
        const char *q = p;
        while (*q == '-' || *q == '*' || *q == ' ' || *q == '\t') q++;
        if (q != p) { p = q; continue; }
        break;
    }
    size_t w = 0;
    while (*p && w + 1 < cap) {
        if (*p == '\n') { snprintf(out + w, cap - w, "  ·  "); w += 3; p++; }
        else out[w++] = *p++;
    }
    if (w >= cap) w = cap - 1;
    out[w] = 0;
    if (!out[0]) snprintf(out, cap, "No content");
}

static int note_list_collect(const app_state *a, int *order) {
    int nf = 0;
    for (int i = 0; i < a->note_count; i++)
        if (!strncmp(a->notes[i].project, a->current_project, 16) && note_matches_query(&a->notes[i], a->note_query))
            order[nf++] = i;
    /* pinned first, then most recently updated */
    for (int i = 1; i < nf; i++) {
        int key = order[i], j = i - 1;
        while (j >= 0) {
            const hibi_note *kj = &a->notes[order[j]], *kk = &a->notes[key];
            bool swap = (kk->pinned > kj->pinned) || (kk->pinned == kj->pinned && kk->updated > kj->updated);
            if (!swap) break;
            order[j + 1] = order[j];
            j--;
        }
        order[j + 1] = key;
    }
    return nf;
}

static void notes_list_pane(cui_ctx *ui, app_state *a, const int *order, int nf) {
    cui_column(ui, .width = CUI_FILL, .height = CUI_FILL, .bg = CUI_COLOR_SURFACE_MUTED, .pad = 12, .gap = 10) {
        cui_row(ui, .gap = 8, .pad_x = 4, .pad_top = 4, .align = CUI_ALIGN_CENTER) {
            cui_text(ui, "Notes", .font = CUI_FONT_MEDIUM, .size = 16, .width = CUI_FILL, .nowrap = true);
            if (cui_icon_button(ui, CUI_ICON_SQUARE_PEN, .tooltip = "New note", .shortcut = "Ctrl N")) {
                int idx = add_note(a, a->current_project);
                if (idx >= 0) { a->selected_note = idx; a->one_pane_list = false; save_state(a); }
            }
        }
        cui_search(ui, "notes-q", a->note_query, sizeof a->note_query, .placeholder = "Search notes", .size = CUI_SIZE_SM, .width = CUI_FILL, .clearable = true);
        cui_scroll(ui, .id = "notes-list", .gap = 2, .fade_edges = true) {
            int shown = 0;
            for (int k = 0; k < nf; k++) {
                int i = order[k];
                hibi_note *n = &a->notes[i];
                char preview[80];
                note_preview(n, preview, sizeof preview);
                char date_s[8];
                time_t t = (time_t)n->updated;
                struct tm v;
                localtime_r(&t, &v);
                strftime(date_s, sizeof date_s, "%m/%d", &v);
                cui_push_id_int(ui, i);
                if (cui_list_item(ui, n->title[0] ? n->title : "Untitled", .subtitle = preview, .selected = a->selected_note == i,
                                  .icon = n->pinned ? CUI_ICON_BOOKMARK : CUI_ICON_FILE_TEXT, .trailing = date_s)) {
                    a->selected_note = i;
                    a->one_pane_list = false;
                }
                cui_context_menu(ui, "note-menu") {
                    if (cui_menu_item(ui, n->pinned ? "Unpin" : "Pin to top", .icon = CUI_ICON_BOOKMARK, .checked = n->pinned != 0)) {
                        n->pinned = !n->pinned;
                        save_state(a);
                    }
                    cui_menu_separator(ui);
                    if (cui_menu_item(ui, "Delete note", .icon = CUI_ICON_TRASH_2, .danger = true)) {
                        snprintf(a->pending_delete_note, sizeof a->pending_delete_note, "%s", n->id);
                        a->show_delete_note = true;
                    }
                }
                cui_pop_id(ui);
                shown++;
            }
            if (shown == 0)
                if (cui_empty_state(ui, a->note_query[0] ? "No notes found" : "No notes yet", .icon = CUI_ICON_SEARCH,
                                    .description = a->note_query[0] ? "Try another search." : "Press the pen button to start one.",
                                    .action = a->note_query[0] ? NULL : "New note")) {
                    int idx = add_note(a, a->current_project);
                    if (idx >= 0) { a->selected_note = idx; a->one_pane_list = false; save_state(a); }
                }
        }
    }
}

static void notes_editor_pane(cui_ctx *ui, app_state *a) {
    hibi_note *n = NULL;
    if (a->selected_note >= 0 && a->selected_note < a->note_count && !strncmp(a->notes[a->selected_note].project, a->current_project, 16))
        n = &a->notes[a->selected_note];

    cui_column(ui, .width = CUI_FILL, .height = CUI_FILL, .pad = 20, .gap = 14) {
        if (!n) {
            cui_spacer(ui);
            if (cui_empty_state(ui, "Nothing selected", .icon = CUI_ICON_NOTEBOOK_PEN,
                                .description = "Pick a note on the left or start a new one.", .action = "New note")) {
                int idx = add_note(a, a->current_project);
                if (idx >= 0) { a->selected_note = idx; save_state(a); }
            }
            cui_spacer(ui);
            return;
        }
        cui_row(ui, .gap = 8, .align = CUI_ALIGN_CENTER) {
            if (cui_icon_button(ui, CUI_ICON_BOOKMARK, .tooltip = n->pinned ? "Unpin" : "Pin", .selected = n->pinned != 0,
                                .color = n->pinned ? CUI_COLOR_ACCENT : CUI_TRANSPARENT)) {
                n->pinned = !n->pinned;
                n->updated = (double)time(NULL);
                save_state(a);
            }
            cui_input(ui, "note-tags", n->tags, sizeof n->tags, .placeholder = "tags, comma, separated", .icon = CUI_ICON_TAG, .size = CUI_SIZE_SM, .width = CUI_FILL);
            if (cui_icon_button(ui, CUI_ICON_TRASH_2, .tooltip = "Delete note", .variant = CUI_BUTTON_GHOST)) {
                snprintf(a->pending_delete_note, sizeof a->pending_delete_note, "%s", n->id);
                a->show_delete_note = true;
            }
        }
        int title_changed = cui_input(ui, "note-title", n->title, sizeof n->title, .placeholder = "Title", .size = CUI_SIZE_LG);
        int body_changed = cui_textarea(ui, "note-body", n->body, sizeof n->body, .placeholder = "Start writing", .height = -1);
        if ((title_changed | body_changed) & CUI_CHANGED) {
            n->updated = (double)time(NULL);
            save_state(a);
        }
        int words = 0;
        bool in_word = false;
        for (const char *p = n->body; *p; p++) {
            bool ws = !isspace((unsigned char)*p);
            if (!ws) { in_word = false; continue; }
            if (!in_word && isalnum((unsigned char)*p)) { words++; in_word = true; }
        }
        cui_textf(ui, "%d words  ·  %d characters", words, (int)strlen(n->body));
    }
}

static void view_notes(cui_ctx *ui, app_state *a) {
    bool one_pane = cui_viewport_size(ui).x < 760;
    int order[MAX_NOTES];
    int nf = note_list_collect(a, order);

    if (a->selected_note < 0 && nf > 0) a->selected_note = order[0];

    /* Ctrl N: new note from anywhere in this view */
    if (cui_shortcut(ui, CUI_MOD_PRIMARY, CUI_KEY_N)) {
        int idx = add_note(a, a->current_project);
        if (idx >= 0) { a->selected_note = idx; a->one_pane_list = false; save_state(a); }
    }

    if (one_pane) {
        if (a->selected_note >= 0 && !a->one_pane_list) {
            cui_column(ui, .width = CUI_FILL, .height = CUI_FILL) {
                cui_row(ui, .pad = 12, .pad_top = 8, .pad_bottom = 0, .gap = 8, .align = CUI_ALIGN_CENTER) {
                    if (cui_icon_button(ui, CUI_ICON_CHEVRON_LEFT, .tooltip = "All notes")) a->one_pane_list = true;
                }
                notes_editor_pane(ui, a);
            }
        } else {
            notes_list_pane(ui, a, order, nf);
        }
        return;
    }

    cui_split(ui, "notes-split", &a->notes_split, .min_first = 240, .min_second = 340) {
        notes_list_pane(ui, a, order, nf);
        cui_split_next(ui);
        notes_editor_pane(ui, a);
    }
}

static void note_delete_dialog(cui_ctx *ui, app_state *a) {
    cui_dialog(ui, "Delete this note?", &a->show_delete_note, .description = "The note will be removed permanently. This cannot be undone.", .width = 380) {
        cui_dialog_footer(ui) {
            if (cui_button(ui, "Cancel")) { a->show_delete_note = false; a->pending_delete_note[0] = 0; }
            if (cui_button(ui, "Delete note", .variant = CUI_BUTTON_DANGER)) {
                for (int i = 0; i < a->note_count; i++) {
                    if (!strcmp(a->notes[i].id, a->pending_delete_note)) { delete_note(a, i); break; }
                }
                a->pending_delete_note[0] = 0;
                a->show_delete_note = false;
                save_state(a);
                cui_toast(ui, "Note deleted", .tone = CUI_TONE_SUCCESS);
            }
        }
    }
}

/* ------------------------------------------------------------------------ */
/* Pomodoro view                                                             */
/* ------------------------------------------------------------------------ */

static void view_pomodoro(cui_ctx *ui, app_state *a) {
    float focus14[14];
    focus_series(a, 14, focus14);
    static const char *day_labels[14];
    char label_store[14][10];
    for (int i = 0; i < 14; i++) {
        char ds[16];
        date_str_days_ago(14 - 1 - i, ds);
        if (i % 2 == 0) snprintf(label_store[i], 10, "%d", atoi(ds + 8)); else label_store[i][0] = 0;
        day_labels[i] = label_store[i];
    }

    double dur = phase_duration_ms(a, a->pom_phase == POM_IDLE ? POM_WORK : a->pom_phase);
    double rem_ms = a->pom_running ? a->pom_end_ms - now_ms() : a->pom_remaining_ms;
    if (rem_ms < 0) rem_ms = 0;
    double rem_s = rem_ms / 1000.0;
    float ratio = dur > 0 ? (float)(rem_ms / dur) : 0.0f;
    int mm = (int)rem_s / 60, ss = (int)rem_s % 60;
    char time_s[16];
    snprintf(time_s, sizeof time_s, "%02d:%02d", mm, ss);

    char today_s[24], week_s[24], sessions_s[8];
    snprintf(today_s, sizeof today_s, "%.0f min", (double)focus_today_minutes(a));
    {
        time_t week0 = start_of_week();
        float sum = 0; int n = 0;
        for (int i = 0; i < a->log_count; i++) {
            const hibi_worklog *l = &a->logs[i];
            if (strncmp(l->project, a->current_project, 16)) continue;
            if (l->at >= (double)week0) { sum += (float)l->seconds; n++; }
        }
        snprintf(week_s, sizeof week_s, "%.0f min", (double)(sum / 60.0f));
        snprintf(sessions_s, sizeof sessions_s, "%d", n);
    }

    cui_scroll(ui, .id = "pomodoro", .width = CUI_FILL, .height = CUI_FILL, .pad = 28, .gap = 20, .fade_edges = true) {
        cui_row(ui, .gap = 12, .align = CUI_ALIGN_END, .wrap = true, .width = CUI_FILL) {
            cui_column(ui, .gap = 2, .width = CUI_GROW(1), .min_width = 220) {
                cui_heading(ui, "Pomodoro", 2);
                cui_secondary(ui, "Work in focused sprints, then take a real break.");
            }
        }

        cui_row(ui, .gap = 16, .wrap = true, .width = CUI_FILL, .align = CUI_ALIGN_STRETCH) {
            /* timer card */
            cui_card(ui, .gap = 6, .pad = 28, .width = CUI_GROW(3), .min_width = 280, .align = CUI_ALIGN_CENTER) {
                cui_badge(ui, phase_name(a->pom_phase), .tone = phase_tone(a->pom_phase), .dot = true);
                cui_box(ui, .height = CUI_PX(6)) {}
                cui_progress_ring(ui, "##pom-ring", ratio, 150);
                cui_box(ui, .height = CUI_PX(2)) {}
                cui_text(ui, time_s, .font = CUI_FONT_DISPLAY, .size = 44, .tabular = true, .nowrap = true);
                cui_textf(ui, "Sprint %d of %d", a->pom_cycles + (a->pom_phase == POM_WORK ? 1 : 0), pom_cycles_per_long);
                cui_box(ui, .height = CUI_PX(4)) {}
                cui_row(ui, .gap = 10) {
                    if (cui_button(ui, a->pom_running ? "Pause" : (a->pom_phase == POM_IDLE ? "Start focus" : "Resume"),
                                   .variant = CUI_BUTTON_PRIMARY, .icon = a->pom_running ? CUI_ICON_PAUSE : CUI_ICON_PLAY, .width = CUI_PX(150))) {
                        if (a->pom_running) pom_pause(a); else pom_start(a);
                    }
                    if (cui_button(ui, "Reset", .variant = CUI_BUTTON_GHOST, .icon = CUI_ICON_ROTATE_CCW)) pom_reset(a);
                    if (cui_button(ui, "Skip", .variant = CUI_BUTTON_GHOST, .icon = CUI_ICON_SKIP_FORWARD, .disabled = a->pom_phase == POM_IDLE && !a->pom_running))
                        pom_advance(ui, a, false, true);
                }
                cui_box(ui, .height = CUI_PX(2)) {}
                cui_row(ui, .gap = 8, .align = CUI_ALIGN_CENTER) {
                    cui_textf(ui, "Focus %.0f min  ·  Break %.0f min  ·  Long %.0f min", (double)a->work_min, (double)a->break_min, (double)a->long_break_min);
                    if (cui_button(ui, "Durations", .variant = CUI_BUTTON_GHOST, .size = CUI_SIZE_SM, .icon = CUI_ICON_SLIDERS_HORIZONTAL))
                        a->view = 4;
                }
            }

            /* today / this week */
            cui_card(ui, .gap = 12, .width = CUI_GROW(2), .min_width = 250) {
                cui_label(ui, "Today");
                cui_row(ui) { cui_text(ui, "Focus time", .color = CUI_COLOR_TEXT_SECONDARY, .width = CUI_FILL); cui_text(ui, today_s, .font = CUI_FONT_MEDIUM, .tabular = true); }
                cui_separator(ui);
                cui_row(ui) { cui_text(ui, "Sessions completed", .color = CUI_COLOR_TEXT_SECONDARY, .width = CUI_FILL); cui_text(ui, sessions_s, .font = CUI_FONT_MEDIUM, .tabular = true); }
                cui_separator(ui);
                cui_row(ui) { cui_text(ui, "This week", .color = CUI_COLOR_TEXT_SECONDARY, .width = CUI_FILL); cui_text(ui, week_s, .font = CUI_FONT_MEDIUM, .tabular = true); }
                cui_separator(ui);
                cui_label(ui, "How it works");
                cui_text(ui, "Finish a focus sprint and it logs automatically. Breaks start on their own if you leave that on in Settings.", .size = 12, .color = CUI_COLOR_TEXT_SECONDARY, .line_height = 1.4f);
            }
        }

        /* 14-day chart */
        cui_card(ui, .gap = 12) {
            cui_row(ui) {
                cui_label(ui, "Focus minutes — last 14 days");
                cui_spacer(ui);
                cui_secondary(ui, "Logged when a sprint completes");
            }
            cui_series series[] = { { "Focus (min)", focus14, 14, { 0 } } };
            cui_bar_chart(ui, "pom-focus14", series, 1, .labels = day_labels, .label_count = 14, .height = 200, .format = "%.0f", .no_legend = true);
        }

        /* recent sessions */
        cui_card(ui, .gap = 10) {
            cui_label(ui, "Recent sessions");
            int shown = 0;
            for (int i = a->log_count - 1; i >= 0 && shown < 5; i--) {
                const hibi_worklog *l = &a->logs[i];
                if (strncmp(l->project, a->current_project, 16)) continue;
                char title[64];
                snprintf(title, sizeof title, "%d min focus session", l->seconds / 60);
                cui_timeline_item(ui, title, .time = l->date, .icon = CUI_ICON_TARGET, .tone = CUI_TONE_SUCCESS, .last = shown == 4);
                shown++;
            }
            if (shown == 0) cui_secondary(ui, "No sessions logged yet in this workspace.");
        }
    }
}

static void task_delete_dialog(cui_ctx *ui, app_state *a) {
    cui_dialog(ui, "Delete this task?", &a->show_delete_task, .description = "The task will be removed permanently. This cannot be undone.", .width = 380) {
        cui_dialog_footer(ui) {
            if (cui_button(ui, "Cancel")) { a->show_delete_task = false; a->pending_delete_task[0] = 0; }
            if (cui_button(ui, "Delete task", .variant = CUI_BUTTON_DANGER)) {
                for (int i = 0; i < a->task_count; i++) {
                    if (!strcmp(a->tasks[i].id, a->pending_delete_task)) { delete_task(a, i); break; }
                }
                a->pending_delete_task[0] = 0;
                a->show_delete_task = false;
                save_state(a);
                cui_toast(ui, "Task deleted", .tone = CUI_TONE_SUCCESS);
            }
        }
    }
}

/* ------------------------------------------------------------------------ */
/* Settings view                                                             */
/* ------------------------------------------------------------------------ */

static void view_settings(cui_ctx *ui, app_state *a) {
    static const char *accents[CUI_ACCENT_COUNT] = { "Neutral", "Violet", "Blue", "Green", "Amber", "Orange", "Coral", "Rose" };
    static const char *themes[] = { "Light", "Dark" };
    bool compact = cui_viewport_size(ui).x < 700;

    cui_scroll(ui, .id = "settings", .width = CUI_FILL, .height = CUI_FILL, .pad = compact ? 16 : 28, .gap = 20, .fade_edges = true) {
        cui_column(ui, .gap = 2, .width = CUI_FILL) {
            cui_heading(ui, "Settings", 2);
            cui_secondary(ui, "Personalize Hibi. Everything is stored locally in your browser.");
        }

        /* appearance */
        cui_card(ui, .gap = 16, .max_width = 720) {
            cui_label(ui, "Appearance");
            cui_row(ui, .gap = 24, .wrap = true, .align = CUI_ALIGN_START, .width = CUI_FILL) {
                cui_column(ui, .min_width = 160, .width = CUI_GROW(1), .gap = 3) {
                    cui_label(ui, "Theme");
                    cui_text(ui, "Applies to the app, immediately.", .size = 12, .color = CUI_COLOR_TEXT_SECONDARY);
                }
                int theme_idx = a->theme == CUI_THEME_DARK ? 1 : 0;
                if (cui_segmented(ui, "theme", themes, 2, &theme_idx, .icons = (const char *const[]){ CUI_ICON_SUN, CUI_ICON_MOON })) {
                    a->theme = theme_idx == 1 ? CUI_THEME_DARK : CUI_THEME_LIGHT;
                    cui_set_theme(ui, (cui_theme_mode)a->theme);
                    save_state(a);
                }
            }
            cui_separator(ui);
            cui_row(ui, .gap = 24, .wrap = true, .align = CUI_ALIGN_START, .width = CUI_FILL) {
                cui_column(ui, .min_width = 160, .width = CUI_GROW(1), .gap = 3) {
                    cui_label(ui, "Accent");
                    cui_text(ui, "Used for selection and focus rings.", .size = 12, .color = CUI_COLOR_TEXT_SECONDARY);
                }
                if (cui_select(ui, "accent", accents, CUI_ACCENT_COUNT, &a->accent, .width = CUI_PX(170))) {
                    cui_set_accent(ui, (cui_accent)a->accent);
                    save_state(a);
                }
            }
            cui_separator(ui);
            cui_row(ui, .gap = 24, .wrap = true, .align = CUI_ALIGN_CENTER, .width = CUI_FILL) {
                cui_column(ui, .min_width = 160, .width = CUI_GROW(1), .gap = 3) {
                    cui_label(ui, "Reduce motion");
                    cui_text(ui, "Keep state changes, drop travel and bounce.", .size = 12, .color = CUI_COLOR_TEXT_SECONDARY);
                }
                if (cui_switch(ui, "##reduce-motion", &a->reduced_motion)) {
                    cui_set_reduced_motion(ui, a->reduced_motion);
                    save_state(a);
                }
            }
        }

        /* focus / pomodoro */
        cui_card(ui, .gap = 16, .max_width = 720) {
            cui_label(ui, "Focus timer");
            bool focus_changed = false;
            focus_changed |= cui_slider(ui, "Focus length", &a->work_min, 5, 90, .step = 5, .show_value = true, .format = "%.0f min");
            focus_changed |= cui_slider(ui, "Short break", &a->break_min, 1, 30, .step = 1, .show_value = true, .format = "%.0f min");
            focus_changed |= cui_slider(ui, "Long break", &a->long_break_min, 5, 45, .step = 5, .show_value = true, .format = "%.0f min");
            focus_changed |= cui_switch(ui, "Sound", &a->sound, .description = "A soft chime when a sprint or break ends.");
            focus_changed |= cui_switch(ui, "Start breaks automatically", &a->auto_break, .description = "The break begins as soon as a focus sprint completes.");
            if (focus_changed) save_state(a);
        }

        /* data */
        cui_card(ui, .gap = 14, .max_width = 720) {
            cui_label(ui, "Your data");
            cui_text(ui, "Hibi for Web stores everything in your browser's local storage on this device. Clearing the browser's site data erases it. Workspaces, tasks, notes and focus history never leave the page.",
                     .size = 13, .color = CUI_COLOR_TEXT_SECONDARY, .line_height = 1.45f);
            char counts[160];
            snprintf(counts, sizeof counts, "%d tasks  ·  %d notes  ·  %d focus sessions stored", a->task_count, a->note_count, a->log_count);
            cui_badge(ui, counts, .tone = CUI_TONE_NEUTRAL);
            cui_row(ui, .gap = 10, .wrap = true) {
                if (cui_button(ui, "Export backup", .icon = CUI_ICON_DOWNLOAD, .variant = CUI_BUTTON_GHOST)) {
                    static char blob[BLOB_CAP];
                    build_blob(a, blob, sizeof blob);
                    js_download("hibi-backup.txt", blob);
                    cui_toast(ui, "Backup downloaded", .description = "hibi-backup.txt is a plain-text snapshot of your data.", .tone = CUI_TONE_SUCCESS);
                }
                if (cui_button(ui, "Clear all data…", .icon = CUI_ICON_TRASH_2, .variant = CUI_BUTTON_DANGER))
                    a->show_clear_data = true;
            }
        }

        /* about */
        cui_card(ui, .gap = 10, .max_width = 720) {
            cui_row(ui, .gap = 10, .align = CUI_ALIGN_CENTER) {
                cui_box(ui, .width = CUI_PX(34), .height = CUI_PX(34), .radius = 8, .bg = CUI_COLOR_ACCENT, .dir = CUI_STACK, .align = CUI_ALIGN_CENTER, .justify = CUI_JUSTIFY_CENTER) {
                    cui_text(ui, "H", .font = CUI_FONT_DISPLAY, .size = 17, .color = CUI_COLOR_ACCENT_FOREGROUND);
                }
                cui_column(ui, .gap = 0, .width = CUI_FILL) {
                    cui_text(ui, "Hibi for Web", .font = CUI_FONT_MEDIUM, .size = 15);
                    cui_text(ui, "v0.1.0 · a port of the Python desktop app", .size = 12, .color = CUI_COLOR_TEXT_MUTED);
                }
            }
            cui_text(ui, "The desktop version of Hibi is written in Python on the nexa toolkit. This build is the same workspace rewritten in C on CUI and compiled to WebAssembly — one codebase, no browser or runtime inside.",
                     .size = 13, .color = CUI_COLOR_TEXT_SECONDARY, .line_height = 1.45f);
            cui_text(ui, "Source: github.com/x017/hibi", .size = 12, .color = CUI_COLOR_TEXT_MUTED);
            cui_text(ui, "Press Ctrl K for the command palette.", .size = 12, .color = CUI_COLOR_TEXT_MUTED);
        }
    }
}

static void clear_data_dialog(cui_ctx *ui, app_state *a) {
    cui_dialog(ui, "Clear all data?", &a->show_clear_data, .description = "Every workspace, task, note and session stored in this browser will be erased. Export a backup first if you want to keep it.", .width = 420) {
        cui_dialog_footer(ui) {
            if (cui_button(ui, "Cancel")) a->show_clear_data = false;
            if (cui_button(ui, "Clear everything", .variant = CUI_BUTTON_DANGER)) {
                default_state(a);
                a->view = 4;
                cui_set_theme(ui, (cui_theme_mode)a->theme);
                cui_set_accent(ui, (cui_accent)a->accent);
                save_state(a);
                a->show_clear_data = false;
                cui_toast(ui, "All data cleared", .tone = CUI_TONE_SUCCESS);
            }
        }
    }
}

/* ------------------------------------------------------------------------ */
/* Shell: sidebar, workspace dialogs, palette, frame                         */
/* ------------------------------------------------------------------------ */

static void add_project(app_state *a, const char *name) {
    if (a->project_count >= MAX_PROJECTS) return;
    hibi_project *p = &a->projects[a->project_count++];
    memset(p, 0, sizeof *p);
    new_id(p->id);
    snprintf(p->name, sizeof p->name, "%s", name);
    p->created = (double)time(NULL);
    memcpy(a->current_project, p->id, sizeof a->current_project);
    a->selected_note = -1;
}

static void delete_project_cascade(app_state *a, int index) {
    if (index < 0 || index >= a->project_count) return;
    char id[16];
    memcpy(id, a->projects[index].id, sizeof id);
    memmove(&a->projects[index], &a->projects[index + 1], sizeof(hibi_project) * (size_t)(a->project_count - index - 1));
    a->project_count--;
    int w = 0;
    for (int i = 0; i < a->task_count; i++) if (strncmp(a->tasks[i].project, id, 16)) a->tasks[w++] = a->tasks[i];
    a->task_count = w;
    w = 0;
    for (int i = 0; i < a->note_count; i++) if (strncmp(a->notes[i].project, id, 16)) a->notes[w++] = a->notes[i];
    a->note_count = w;
    w = 0;
    for (int i = 0; i < a->log_count; i++) if (strncmp(a->logs[i].project, id, 16)) a->logs[w++] = a->logs[i];
    a->log_count = w;
    if (a->project_count == 0) {
        default_state(a);
        return;
    }
    memcpy(a->current_project, a->projects[0].id, sizeof a->current_project);
    a->selected_note = -1;
    save_state(a);
}

static void sidebar_contents(cui_ctx *ui, app_state *a) {
    /* brand */
    cui_row(ui, .gap = 10, .pad_x = 8, .pad_y = 8, .align = CUI_ALIGN_CENTER) {
        cui_box(ui, .width = CUI_PX(26), .height = CUI_PX(26), .radius = 7, .bg = CUI_COLOR_ACCENT, .dir = CUI_STACK, .align = CUI_ALIGN_CENTER, .justify = CUI_JUSTIFY_CENTER) {
            cui_text(ui, "H", .font = CUI_FONT_DISPLAY, .size = 14, .color = CUI_COLOR_ACCENT_FOREGROUND);
        }
        cui_column(ui, .gap = 0, .width = CUI_FILL) {
            cui_text(ui, "Hibi", .font = CUI_FONT_MEDIUM, .size = 15, .nowrap = true);
            cui_text(ui, "local workspace", .size = 11, .color = CUI_COLOR_TEXT_MUTED, .nowrap = true);
        }
    }

    /* primary navigation */
    char open_badge[8] = "";
    int open_n = open_tasks(a);
    if (open_n > 0) snprintf(open_badge, sizeof open_badge, "%d", open_n);
    if (cui_nav_item(ui, "Dashboard", .icon = CUI_ICON_LAYOUT_DASHBOARD, .selected = a->view == 0, .group = "nav")) a->view = 0;
    if (cui_nav_item(ui, "Tasks", .icon = CUI_ICON_LIST_CHECKS, .selected = a->view == 1, .badge = open_badge[0] ? open_badge : NULL, .group = "nav")) a->view = 1;
    if (cui_nav_item(ui, "Notes", .icon = CUI_ICON_NOTEBOOK_PEN, .selected = a->view == 2, .group = "nav")) a->view = 2;
    if (cui_nav_item(ui, "Pomodoro", .icon = CUI_ICON_CLOCK, .selected = a->view == 3, .badge = a->pom_running ? "●" : NULL, .group = "nav")) a->view = 3;

    cui_box(ui, .height = CUI_PX(12)) {}
    cui_nav_section(ui, "Workspaces");
    for (int i = 0; i < a->project_count; i++) {
        hibi_project *p = &a->projects[i];
        bool current = strncmp(a->current_project, p->id, 16) == 0;
        char badge[8] = "";
        int n = count_open_tasks(a, p->id);
        if (n > 0) snprintf(badge, sizeof badge, "%d", n);
        cui_push_id_int(ui, 1000 + i);
        if (cui_nav_item(ui, p->name, .icon = current ? CUI_ICON_FOLDER_OPEN : CUI_ICON_FOLDER, .selected = current, .badge = badge[0] ? badge : NULL, .group = "ws")) {
            if (!current) {
                memcpy(a->current_project, p->id, sizeof a->current_project);
                a->selected_note = -1;
                a->show_nav = false;
                save_state(a);
            }
        }
        cui_context_menu(ui, "ws-menu") {
            if (cui_menu_item(ui, "Rename…", .icon = CUI_ICON_PENCIL)) {
                a->menu_project = i;
                snprintf(a->draft, sizeof a->draft, "%s", p->name);
                a->show_rename_workspace = true;
            }
            if (cui_menu_item(ui, "Delete workspace", .icon = CUI_ICON_TRASH_2, .danger = true, .disabled = a->project_count <= 1)) {
                a->menu_project = i;
                a->show_delete_workspace = true;
            }
        }
        cui_pop_id(ui);
    }
    cui_box(ui, .height = CUI_PX(4)) {}
    if (cui_button(ui, "New workspace", .icon = CUI_ICON_PLUS, .variant = CUI_BUTTON_GHOST, .size = CUI_SIZE_SM, .full_width = true)) {
        a->draft[0] = 0;
        a->show_new_workspace = true;
    }

    cui_spacer(ui);
    if (cui_nav_item(ui, "Settings", .icon = CUI_ICON_SETTINGS, .selected = a->view == 4, .group = "nav")) a->view = 4;
    cui_row(ui, .pad_x = 8, .pad_y = 4, .gap = 6, .align = CUI_ALIGN_CENTER) {
        cui_icon(ui, CUI_ICON_CLOUD, 11, CUI_COLOR_TEXT_MUTED);
        cui_text(ui, "Stored locally · v0.1.0", .size = 11, .color = CUI_COLOR_TEXT_MUTED, .nowrap = true);
    }
}

static void sidebar(cui_ctx *ui, app_state *a) {
    cui_column(ui, .width = CUI_PX(236), .height = CUI_FILL, .bg = CUI_COLOR_SURFACE_MUTED, .pad = 12, .gap = 2) {
        sidebar_contents(ui, a);
    }
}

static void compact_topbar(cui_ctx *ui, app_state *a) {
    cui_row(ui, .gap = 8, .pad_x = 12, .pad_y = 10, .align = CUI_ALIGN_CENTER, .width = CUI_FILL) {
        if (cui_icon_button(ui, CUI_ICON_MENU, .tooltip = "Menu")) a->show_nav = true;
        cui_text(ui, "Hibi", .font = CUI_FONT_MEDIUM, .size = 15);
        cui_spacer(ui);
        if (cui_icon_button(ui, CUI_ICON_COMMAND, .tooltip = "Command palette (Ctrl K)")) a->palette = true;
        bool dark = cui_get_theme_mode(ui) == CUI_THEME_DARK;
        if (cui_icon_button(ui, dark ? CUI_ICON_SUN : CUI_ICON_MOON, .tooltip = "Toggle theme")) {
            a->theme = dark ? CUI_THEME_LIGHT : CUI_THEME_DARK;
            cui_set_theme(ui, (cui_theme_mode)a->theme);
            save_state(a);
        }
    }
    cui_separator(ui);
}

static void new_workspace_dialog(cui_ctx *ui, app_state *a) {
    cui_dialog(ui, "New workspace", &a->show_new_workspace, .description = "Workspaces keep separate tasks, notes and focus history.", .width = 400) {
        int typed = cui_input(ui, "ws-name", a->draft, sizeof a->draft, .label = "Name", .placeholder = "e.g. Client project", .autofocus = true);
        cui_dialog_footer(ui) {
            if (cui_button(ui, "Cancel")) a->show_new_workspace = false;
            bool submit = (typed & CUI_SUBMITTED) != 0;
            if (cui_button(ui, "Create workspace", .variant = CUI_BUTTON_PRIMARY) || submit) {
                if (!a->draft[0]) {
                    cui_toast(ui, "Enter a name", .tone = CUI_TONE_WARNING);
                } else if (a->project_count >= MAX_PROJECTS) {
                    cui_toast(ui, "Workspace limit reached", .tone = CUI_TONE_WARNING);
                } else {
                    add_project(a, a->draft);
                    save_state(a);
                    a->draft[0] = 0;
                    a->show_new_workspace = false;
                    cui_toast(ui, "Workspace created", .tone = CUI_TONE_SUCCESS);
                }
            }
        }
    }
}

static void rename_workspace_dialog(cui_ctx *ui, app_state *a) {
    if (a->menu_project < 0 || a->menu_project >= a->project_count) { a->show_rename_workspace = false; return; }
    cui_dialog(ui, "Rename workspace", &a->show_rename_workspace, .width = 400) {
        int typed = cui_input(ui, "ws-rename", a->draft, sizeof a->draft, .label = "Name", .autofocus = true);
        cui_dialog_footer(ui) {
            if (cui_button(ui, "Cancel")) a->show_rename_workspace = false;
            bool submit = (typed & CUI_SUBMITTED) != 0;
            if (cui_button(ui, "Rename", .variant = CUI_BUTTON_PRIMARY) || submit) {
                if (!a->draft[0]) {
                    cui_toast(ui, "Enter a name", .tone = CUI_TONE_WARNING);
                } else {
                    snprintf(a->projects[a->menu_project].name, sizeof a->projects[a->menu_project].name, "%s", a->draft);
                    save_state(a);
                    a->show_rename_workspace = false;
                    cui_toast(ui, "Workspace renamed", .tone = CUI_TONE_SUCCESS);
                }
            }
        }
    }
}

static void delete_workspace_dialog(cui_ctx *ui, app_state *a) {
    if (a->menu_project < 0 || a->menu_project >= a->project_count) { a->show_delete_workspace = false; return; }
    char desc[192];
    snprintf(desc, sizeof desc, "“%s” and its tasks, notes and focus history will be deleted permanently.", a->projects[a->menu_project].name);
    cui_dialog(ui, "Delete workspace?", &a->show_delete_workspace, .description = desc, .width = 420) {
        cui_dialog_footer(ui) {
            if (cui_button(ui, "Cancel")) a->show_delete_workspace = false;
            if (cui_button(ui, "Delete workspace", .variant = CUI_BUTTON_DANGER)) {
                delete_project_cascade(a, a->menu_project);
                a->menu_project = -1;
                a->show_delete_workspace = false;
                cui_toast(ui, "Workspace deleted", .tone = CUI_TONE_SUCCESS);
            }
        }
    }
}

/* --- command palette --- */

enum {
    CMD_NEW_TASK = 0, CMD_NEW_NOTE,
    CMD_GO_DASH, CMD_GO_TASKS, CMD_GO_NOTES, CMD_GO_POMODORO, CMD_GO_SETTINGS,
    CMD_TOGGLE_THEME, CMD_POM_TOGGLE, CMD_EXPORT
};
static const cui_command palette_commands[] = {
    { "New task", CUI_ICON_PLUS, "Create", NULL },
    { "New note", CUI_ICON_SQUARE_PEN, "Create", NULL },
    { "Go to dashboard", CUI_ICON_LAYOUT_DASHBOARD, "Navigation", NULL },
    { "Go to tasks", CUI_ICON_LIST_CHECKS, "Navigation", NULL },
    { "Go to notes", CUI_ICON_NOTEBOOK_PEN, "Navigation", NULL },
    { "Go to pomodoro", CUI_ICON_CLOCK, "Navigation", NULL },
    { "Go to settings", CUI_ICON_SETTINGS, "Navigation", NULL },
    { "Toggle light/dark theme", CUI_ICON_MOON, "Appearance", NULL },
    { "Start or pause focus session", CUI_ICON_PLAY, "Pomodoro", NULL },
    { "Export backup", CUI_ICON_DOWNLOAD, "Data", NULL },
};

static void run_command(cui_ctx *ui, app_state *a, int cmd) {
    switch (cmd) {
    case CMD_NEW_TASK: a->view = 1; break;
    case CMD_NEW_NOTE: {
        int idx = add_note(a, a->current_project);
        if (idx >= 0) { a->selected_note = idx; a->one_pane_list = false; save_state(a); }
        a->view = 2;
        break;
    }
    case CMD_GO_DASH: a->view = 0; break;
    case CMD_GO_TASKS: a->view = 1; break;
    case CMD_GO_NOTES: a->view = 2; break;
    case CMD_GO_POMODORO: a->view = 3; break;
    case CMD_GO_SETTINGS: a->view = 4; break;
    case CMD_TOGGLE_THEME:
        a->theme = a->theme == CUI_THEME_DARK ? CUI_THEME_LIGHT : CUI_THEME_DARK;
        cui_set_theme(ui, (cui_theme_mode)a->theme);
        save_state(a);
        break;
    case CMD_POM_TOGGLE:
        if (a->pom_running) pom_pause(a); else pom_start(a);
        a->view = 3;
        break;
    case CMD_EXPORT: {
        static char blob[BLOB_CAP];
        build_blob(a, blob, sizeof blob);
        js_download("hibi-backup.txt", blob);
        cui_toast(ui, "Backup downloaded", .tone = CUI_TONE_SUCCESS);
        break;
    }
    default: break;
    }
}

static void frame(cui_ctx *ui, void *user) {
    app_state *a = user;
    static bool chrome_applied;
    if (!chrome_applied) { cui_set_reduced_motion(ui, a->reduced_motion); chrome_applied = true; }

    if (cui_shortcut(ui, CUI_MOD_PRIMARY, CUI_KEY_K)) a->palette = true;

    /* pomodoro tick */
    if (a->pom_running) {
        cui_request_wakeup(ui, 0.25f);
        if (now_ms() >= a->pom_end_ms) pom_advance(ui, a, true, false);
    }

    bool compact = cui_viewport_size(ui).x < 860;

    cui_row(ui, .width = CUI_FILL, .height = CUI_FILL, .bg = CUI_COLOR_BACKGROUND) {
        if (!compact) sidebar(ui, a);
        cui_column(ui, .width = CUI_FILL, .height = CUI_FILL) {
            if (compact) compact_topbar(ui, a);
            switch (a->view) {
            case 1: view_tasks(ui, a); break;
            case 2: view_notes(ui, a); break;
            case 3: view_pomodoro(ui, a); break;
            case 4: view_settings(ui, a); break;
            default: view_dashboard(ui, a); break;
            }
        }
    }

    if (compact)
        cui_sheet(ui, "Hibi", &a->show_nav, .side = CUI_SIDE_LEFT, .size = 272) { sidebar_contents(ui, a); }

    /* overlays */
    task_editor_dialog(ui, a);
    task_delete_dialog(ui, a);
    note_delete_dialog(ui, a);
    new_workspace_dialog(ui, a);
    rename_workspace_dialog(ui, a);
    delete_workspace_dialog(ui, a);
    clear_data_dialog(ui, a);

    int cmd = cui_command_palette(ui, &a->palette, palette_commands, (int)(sizeof palette_commands / sizeof palette_commands[0]));
    if (cmd >= 0) run_command(ui, a, cmd);
}

int main(void) {
    static app_state a;
    id_counter = (unsigned long)((uint64_t)now_ms() & 0xffffffull);
    load_state(&a);
    return cui_app_run(&(cui_app_desc){ .title = "Hibi", .width = 1280, .height = 840,
                                        .min_width = 540, .min_height = 480,
                                        .theme = (cui_theme_mode)(a.theme == CUI_THEME_DARK ? CUI_THEME_DARK : CUI_THEME_LIGHT),
                                        .accent = (cui_accent)a.accent }, frame, &a);
}
