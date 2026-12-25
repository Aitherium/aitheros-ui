/*
 * pam_aither_hello.c — Fail-closed Linux PAM module for Aither Hello (local Face + Voice login).
 *
 * Security & reliability invariants:
 *   - Exports ONLY pam_sm_authenticate, pam_sm_setcred, pam_sm_acct_mgmt.
 *   - Enforces strict CLOCK_MONOTONIC non-blocking connect/send/recv deadline.
 *   - Fails soft to PAM_IGNORE if daemon is offline, timed out, or user is unenrolled,
 *     so password / PIN / fprintd fallback NEVER hangs or locks out the user.
 *   - Returns PAM_AUTH_ERR on explicit daemon denial (mismatch, spoof liveness, lockout, tamper).
 *   - Probes /run/aither-hello/aither-hello.sock first, then /run/user/<uid>/aither-hello.sock.
 */
#define _POSIX_C_SOURCE 200809L

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pwd.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#if defined(__has_include) && __has_include(<security/pam_modules.h>)
#include <security/pam_modules.h>
#include <security/pam_ext.h>
#else
/* Standard Linux-PAM 1.x ABI declarations for headerless bootc builds. */
typedef struct pam_handle pam_handle_t;
#define PAM_SUCCESS      0
#define PAM_AUTH_ERR     7
#define PAM_USER_UNKNOWN 10
#define PAM_IGNORE       25
#define PAM_SERVICE      1
extern int pam_get_user(pam_handle_t *pamh, const char **user, const char *prompt);
extern int pam_get_item(const pam_handle_t *pamh, int item_type, const void **item);
#endif

#define AITHER_EXPORT __attribute__((visibility("default")))
#define SYSTEM_SOCK_PATH "/run/aither-hello/aither-hello.sock"
#define DEFAULT_TIMEOUT_MS 5000
#define MIN_TIMEOUT_MS 400
#define MAX_TIMEOUT_MS 15000

static int64_t monotonic_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return 0;
    }
    return (int64_t)ts.tv_sec * 1000LL + (int64_t)(ts.tv_nsec / 1000000LL);
}

static bool json_escape(const char *src, char *dst, size_t dst_len) {
    size_t j = 0;
    if (!src || !dst || dst_len < 2) {
        return false;
    }
    for (size_t i = 0; src[i] != '\0'; ++i) {
        unsigned char c = (unsigned char)src[i];
        if (c < 0x20 || c == 0x7f) {
            return false;
        }
        if (c == '"' || c == '\\') {
            if (j + 2 >= dst_len) {
                return false;
            }
            dst[j++] = '\\';
            dst[j++] = (char)c;
        } else {
            if (j + 1 >= dst_len) {
                return false;
            }
            dst[j++] = (char)c;
        }
    }
    dst[j] = '\0';
    return true;
}

static bool extract_json_string_field(const char *json, const char *key, char *out, size_t out_len) {
    char pattern[64];
    int n = snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    if (n <= 0 || (size_t)n >= sizeof(pattern)) {
        return false;
    }
    const char *p = strstr(json, pattern);
    if (!p) {
        return false;
    }
    p += strlen(pattern);
    while (*p == ' ' || *p == '\t') {
        ++p;
    }
    if (*p != ':') {
        return false;
    }
    ++p;
    while (*p == ' ' || *p == '\t') {
        ++p;
    }
    if (*p != '"') {
        return false;
    }
    ++p;
    size_t j = 0;
    while (*p != '\0' && *p != '"') {
        if (*p == '\\' && p[1] != '\0') {
            ++p;
        }
        if (j + 1 >= out_len) {
            break;
        }
        out[j++] = *p++;
    }
    out[j] = '\0';
    return (*p == '"');
}

static bool resolve_socket_path(const char *explicit_sock, const char *user, char *out, size_t out_len) {
    struct stat st;
    if (explicit_sock && explicit_sock[0] != '\0') {
        if (strlen(explicit_sock) >= out_len) {
            return false;
        }
        strcpy(out, explicit_sock);
        return true;
    }
    if (stat(SYSTEM_SOCK_PATH, &st) == 0 && S_ISSOCK(st.st_mode)) {
        if (strlen(SYSTEM_SOCK_PATH) >= out_len) {
            return false;
        }
        strcpy(out, SYSTEM_SOCK_PATH);
        return true;
    }
    if (user && user[0] != '\0') {
        struct passwd pwd;
        struct passwd *res = NULL;
        char buf[1024];
        if (getpwnam_r(user, &pwd, buf, sizeof(buf), &res) == 0 && res != NULL) {
            int n = snprintf(out, out_len, "/run/user/%u/aither-hello.sock", (unsigned int)res->pw_uid);
            if (n > 0 && (size_t)n < out_len && stat(out, &st) == 0 && S_ISSOCK(st.st_mode)) {
                return true;
            }
        }
    }
    return false;
}

static int talk_daemon(const char *sock_path, const char *req_line, char *resp_buf, size_t resp_len, int timeout_ms) {
    struct sockaddr_un addr;
    size_t path_len = strlen(sock_path);
    if (path_len == 0 || path_len >= sizeof(addr.sun_path)) {
        return -1;
    }
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) {
        return -1;
    }
    int fl = fcntl(fd, F_GETFL, 0);
    if (fl >= 0) {
        (void)fcntl(fd, F_SETFL, fl | O_NONBLOCK);
    }

    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    memcpy(addr.sun_path, sock_path, path_len + 1);

    int64_t deadline = monotonic_ms() + timeout_ms;
    int rc = connect(fd, (struct sockaddr *)&addr, sizeof(addr));
    if (rc != 0) {
        if (errno != EINPROGRESS) {
            close(fd);
            return -1;
        }
        int64_t rem = deadline - monotonic_ms();
        if (rem <= 0) {
            close(fd);
            return -1;
        }
        struct pollfd pfd = { .fd = fd, .events = POLLOUT, .revents = 0 };
        if (poll(&pfd, 1, (int)rem) <= 0) {
            close(fd);
            return -1;
        }
        int so_err = 0;
        socklen_t slen = sizeof(so_err);
        if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &so_err, &slen) != 0 || so_err != 0) {
            close(fd);
            return -1;
        }
    }

    size_t to_send = strlen(req_line);
    size_t sent = 0;
    while (sent < to_send) {
        int64_t rem = deadline - monotonic_ms();
        if (rem <= 0) {
            close(fd);
            return -1;
        }
        struct pollfd pfd = { .fd = fd, .events = POLLOUT, .revents = 0 };
        int pr = poll(&pfd, 1, (int)rem);
        if (pr <= 0) {
            close(fd);
            return -1;
        }
        ssize_t w = send(fd, req_line + sent, to_send - sent, MSG_NOSIGNAL);
        if (w < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) {
                continue;
            }
            close(fd);
            return -1;
        }
        sent += (size_t)w;
    }

    size_t got = 0;
    while (got + 1 < resp_len) {
        int64_t rem = deadline - monotonic_ms();
        if (rem <= 0) {
            close(fd);
            return -1;
        }
        struct pollfd pfd = { .fd = fd, .events = POLLIN, .revents = 0 };
        int pr = poll(&pfd, 1, (int)rem);
        if (pr <= 0) {
            close(fd);
            return -1;
        }
        ssize_t r = recv(fd, resp_buf + got, resp_len - 1 - got, 0);
        if (r < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) {
                continue;
            }
            close(fd);
            return -1;
        }
        if (r == 0) {
            break;
        }
        got += (size_t)r;
        resp_buf[got] = '\0';
        char *nl = strchr(resp_buf, '\n');
        if (nl) {
            *nl = '\0';
            break;
        }
    }
    resp_buf[got] = '\0';
    close(fd);
    return got > 0 ? 0 : -1;
}

AITHER_EXPORT int pam_sm_authenticate(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)flags;
    const char *explicit_sock = NULL;
    const char *explicit_svc = NULL;
    int timeout_ms = DEFAULT_TIMEOUT_MS;

    for (int i = 0; i < argc; ++i) {
        if (!argv || !argv[i]) {
            continue;
        }
        if (strncmp(argv[i], "socket=", 7) == 0) {
            explicit_sock = argv[i] + 7;
        } else if (strncmp(argv[i], "service=", 8) == 0) {
            explicit_svc = argv[i] + 8;
        } else if (strncmp(argv[i], "timeout=", 8) == 0) {
            int v = atoi(argv[i] + 8);
            if (v >= MIN_TIMEOUT_MS && v <= MAX_TIMEOUT_MS) {
                timeout_ms = v;
            }
        }
    }

    const char *user = NULL;
    if (!pamh || pam_get_user(pamh, &user, NULL) != PAM_SUCCESS || !user || user[0] == '\0') {
        return PAM_USER_UNKNOWN;
    }

    const char *service = explicit_svc;
    if (!service || service[0] == '\0') {
        const void *item = NULL;
        if (pam_get_item(pamh, PAM_SERVICE, &item) == PAM_SUCCESS && item != NULL) {
            service = (const char *)item;
        } else {
            service = "login";
        }
    }

    char sock_path[256];
    if (!resolve_socket_path(explicit_sock, user, sock_path, sizeof(sock_path))) {
        return PAM_IGNORE;
    }

    char esc_user[256];
    char esc_svc[128];
    if (!json_escape(user, esc_user, sizeof(esc_user)) || !json_escape(service, esc_svc, sizeof(esc_svc))) {
        return PAM_IGNORE;
    }

    int daemon_budget = timeout_ms > 500 ? (timeout_ms - 350) : timeout_ms;
    char req[512];
    int n = snprintf(
        req,
        sizeof(req),
        "{\"op\":\"verify\",\"user\":\"%s\",\"service\":\"%s\",\"timeout_ms\":%d}\n",
        esc_user,
        esc_svc,
        daemon_budget
    );
    if (n <= 0 || (size_t)n >= sizeof(req)) {
        return PAM_IGNORE;
    }

    char resp[4096];
    if (talk_daemon(sock_path, req, resp, sizeof(resp), timeout_ms) != 0) {
        return PAM_IGNORE;
    }

    char decision[64];
    if (!extract_json_string_field(resp, "decision", decision, sizeof(decision))) {
        return PAM_IGNORE;
    }

    if (strcmp(decision, "allow") == 0) {
        return PAM_SUCCESS;
    }
    if (strcmp(decision, "deny") == 0) {
        return PAM_AUTH_ERR;
    }
    /* not_enrolled, disabled, unavailable -> fail soft to password/PIN/fprintd */
    return PAM_IGNORE;
}

AITHER_EXPORT int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)pamh;
    (void)flags;
    (void)argc;
    (void)argv;
    return PAM_IGNORE;
}

AITHER_EXPORT int pam_sm_acct_mgmt(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)pamh;
    (void)flags;
    (void)argc;
    (void)argv;
    return PAM_IGNORE;
}
