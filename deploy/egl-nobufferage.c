#define _GNU_SOURCE
#include <dlfcn.h>
#include <string.h>
#include <stdlib.h>
#include <stdint.h>

typedef void *EGLDisplay;
typedef void *EGLSurface;
typedef unsigned int EGLenum;
typedef unsigned int EGLBoolean;
typedef int32_t EGLint;

/* EGL_EXTENSIONS is 0x3055 (0x3053 is EGL_VENDOR — using the wrong value made
 * this shim a silent no-op; that was the original ghosting "fix" failure). */
#define EGL_EXTENSIONS        0x3055
#define EGL_BUFFER_AGE_EXT    0x327B

/* ---- eglQueryString: hide buffer-age / damage / partial-update extensions ---- */
static const char *(*real_eglQueryString)(EGLDisplay, EGLenum);

static void strip(char *s, const char *tok)
{
    size_t tl = strlen(tok);
    char *p = s;
    while ((p = strstr(p, tok)) != NULL) {
        int left_ok = (p == s) || (p[-1] == ' ');
        int right_ok = (p[tl] == '\0') || (p[tl] == ' ');
        if (left_ok && right_ok) {
            char *end = p + tl;
            if (*end == ' ') end++;
            memmove(p, end, strlen(end) + 1);
        } else {
            p += tl;
        }
    }
}

const char *eglQueryString(EGLDisplay dpy, EGLenum name)
{
    if (!real_eglQueryString)
        real_eglQueryString = dlsym(RTLD_NEXT, "eglQueryString");
    const char *s = real_eglQueryString(dpy, name);
    if (!s || name != EGL_EXTENSIONS)
        return s;
    if (!strstr(s, "EGL_EXT_buffer_age") && !strstr(s, "EGL_KHR_swap_buffers_with_damage") &&
        !strstr(s, "EGL_EXT_swap_buffers_with_damage") && !strstr(s, "EGL_KHR_partial_update"))
        return s;
    static char buf[8192];
    strncpy(buf, s, sizeof(buf) - 1);
    buf[sizeof(buf) - 1] = '\0';
    strip(buf, "EGL_EXT_buffer_age");
    strip(buf, "EGL_KHR_swap_buffers_with_damage");
    strip(buf, "EGL_EXT_swap_buffers_with_damage");
    strip(buf, "EGL_KHR_partial_update");
    return buf;
}

/* ---- eglQuerySurface: force buffer age = 0 (undefined => full redraw) ---- */
static EGLBoolean (*real_eglQuerySurface)(EGLDisplay, EGLSurface, EGLint, EGLint *);

EGLBoolean eglQuerySurface(EGLDisplay dpy, EGLSurface surf, EGLint attr, EGLint *value)
{
    if (!real_eglQuerySurface)
        real_eglQuerySurface = dlsym(RTLD_NEXT, "eglQuerySurface");
    EGLBoolean r = real_eglQuerySurface(dpy, surf, attr, value);
    if (attr == EGL_BUFFER_AGE_EXT && value)
        *value = 0;
    return r;
}

/* ---- eglSwapBuffers: the kmsro copy-blit into the simpledrm scanout buffer
 *      happens INSIDE the real swap and is async; simpledrm's legacy page-flip
 *      ignores dma-buf fences. glFinish AFTER the swap so the copy (and its
 *      cache write-back) completes before the buffer is scanned out. ---- */
static EGLBoolean (*real_eglSwapBuffers)(EGLDisplay, EGLSurface);
static void (*real_glFinish)(void);

EGLBoolean eglSwapBuffers(EGLDisplay dpy, EGLSurface surf)
{
    if (!real_eglSwapBuffers)
        real_eglSwapBuffers = dlsym(RTLD_NEXT, "eglSwapBuffers");
    EGLBoolean r = real_eglSwapBuffers(dpy, surf);
    if (!real_glFinish)
        real_glFinish = dlsym(RTLD_NEXT, "glFinish");
    if (real_glFinish)
        real_glFinish();
    return r;
}

/* ---- eglGetProcAddress: cogl fetches the damage procs here (bypasses plain
 *      symbol interposition). Null them so cogl falls back to full-frame
 *      eglSwapBuffers; hand out our wrapped query functions too. ---- */
static void *(*real_eglGetProcAddress)(const char *);

void (*eglGetProcAddress(const char *name))(void)
{
    if (!real_eglGetProcAddress)
        real_eglGetProcAddress = dlsym(RTLD_NEXT, "eglGetProcAddress");
    if (name) {
        if (!strcmp(name, "eglSwapBuffersWithDamageKHR") ||
            !strcmp(name, "eglSwapBuffersWithDamageEXT") ||
            !strcmp(name, "eglSetDamageRegionKHR"))
            return NULL;
        if (!strcmp(name, "eglQueryString"))
            return (void (*)(void))eglQueryString;
        if (!strcmp(name, "eglQuerySurface"))
            return (void (*)(void))eglQuerySurface;
    }
    return real_eglGetProcAddress(name);
}