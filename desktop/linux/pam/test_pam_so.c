/*
 * test_pam_so.c — Live dlopen + libpam verification harness for pam_aither_hello.so.
 *
 * Usage:
 *   ./test_pam_so --so ./pam_aither_hello.so --service sudo --user <username> -- socket=/tmp/hello.sock
 */
#define _POSIX_C_SOURCE 200809L

#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct pam_handle {
    const char *user;
    const char *service;
} pam_handle_t;

#define PAM_SUCCESS      0
#define PAM_AUTH_ERR     7
#define PAM_USER_UNKNOWN 10
#define PAM_IGNORE       25
#define PAM_SERVICE      1

/* Exported PAM host symbols resolved by dlopen'd pam_aither_hello.so (-rdynamic). */
int pam_get_user(pam_handle_t *pamh, const char **user, const char *prompt) {
    (void)prompt;
    if (!pamh || !user || !pamh->user) {
        return PAM_USER_UNKNOWN;
    }
    *user = pamh->user;
    return PAM_SUCCESS;
}

int pam_get_item(const pam_handle_t *pamh, int item_type, const void **item) {
    if (!pamh || !item) {
        return PAM_AUTH_ERR;
    }
    if (item_type == PAM_SERVICE) {
        *item = pamh->service;
        return PAM_SUCCESS;
    }
    return PAM_AUTH_ERR;
}

static const char *pam_rc_name(int rc) {
    switch (rc) {
        case PAM_SUCCESS: return "PAM_SUCCESS";
        case PAM_AUTH_ERR: return "PAM_AUTH_ERR";
        case PAM_USER_UNKNOWN: return "PAM_USER_UNKNOWN";
        case PAM_IGNORE: return "PAM_IGNORE";
        default: return "PAM_OTHER";
    }
}

typedef int (*pam_sm_auth_fn)(pam_handle_t *, int, int, const char **);

int main(int argc, char **argv) {
    const char *so_path = NULL;
    const char *service = "swaylock";
    const char *user = NULL;
    int mod_argc = 0;
    const char **mod_argv = NULL;

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--so") == 0 && i + 1 < argc) {
            so_path = argv[++i];
        } else if (strcmp(argv[i], "--service") == 0 && i + 1 < argc) {
            service = argv[++i];
        } else if (strcmp(argv[i], "--user") == 0 && i + 1 < argc) {
            user = argv[++i];
        } else if (strcmp(argv[i], "--") == 0) {
            mod_argc = argc - (i + 1);
            mod_argv = (const char **)&argv[i + 1];
            break;
        }
    }

    if (!so_path || !user) {
        fprintf(stderr, "Usage: %s --so <pam_aither_hello.so> --service <svc> --user <user> [-- args...]\n", argv[0]);
        return 2;
    }

    void *handle = dlopen(so_path, RTLD_NOW | RTLD_LOCAL);
    if (!handle) {
        fprintf(stderr, "dlopen failed: %s\n", dlerror());
        return 3;
    }

    pam_sm_auth_fn fn = (pam_sm_auth_fn)dlsym(handle, "pam_sm_authenticate");
    if (!fn) {
        fprintf(stderr, "dlsym pam_sm_authenticate failed: %s\n", dlerror());
        dlclose(handle);
        return 4;
    }

    pam_handle_t h = { .user = user, .service = service };
    int rc = fn(&h, 0, mod_argc, mod_argv);
    printf("%s (%d)\n", pam_rc_name(rc), rc);
    dlclose(handle);
    return 0;
}
