/*
 * gles3_stress.c — GLES3 / 3D rendering stress demo for TW220 (SC8280XP, Adreno 690).
 *
 * Renders headlessly through a surfaceless (or device-platform pbuffer) EGL context:
 *   - N-pass ping-pong FBO chain at 1024x1024 with an ALU-heavy fragment shader
 *     (sin/cos/sqrt/normalize + texture fetch) -> shader cores + texture bandwidth
 *   - instanced cube geometry into the main target -> vertex / primitive throughput
 *   - glFinish() every frame -> real GPU completion time, not just command submission
 *   - optional glReadPixels() every K frames -> readback path
 *
 * Every 5 s it prints one STAT line (CSV friendly) so the run can be logged and
 * post-processed. Exit code 0 = clean, 2 = fatal, 3 = GL/EGL error seen mid-run.
 *
 * Build (native aarch64, Debian/Ubuntu):
 *   gcc -O2 -o gles3_stress gles3_stress.c -lEGL -lGLESv2 -lm
 *
 * Usage:
 *   ./gles3_stress --duration 30 --w 1280 --h 720 --passes 4 --instances 4096
 */

#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
#include <unistd.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>

#ifndef EGL_PLATFORM_SURFACELESS_MESA
#define EGL_PLATFORM_SURFACELESS_MESA 0x31DD
#endif

static int g_fatal;
static const char *g_where = "init";

static void fail(const char *msg)
{
    fprintf(stderr, "FATAL[%s]: %s (egl=0x%04x gl=0x%04x)\n", g_where, msg,
            (unsigned)eglGetError(), (unsigned)glGetError());
    exit(2);
}

static double now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

static GLuint compile_shader(GLenum type, const char *src)
{
    GLuint s = glCreateShader(type);
    glShaderSource(s, 1, &src, NULL);
    glCompileShader(s);
    GLint ok = 0;
    glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[4096] = {0};
        glGetShaderInfoLog(s, sizeof(log) - 1, NULL, log);
        fprintf(stderr, "shader compile failed:\n%s\n", log);
        fail("shader compile");
    }
    return s;
}

static GLuint link_program(GLuint vs, GLuint fs)
{
    GLuint p = glCreateProgram();
    glAttachShader(p, vs);
    glAttachShader(p, fs);
    glLinkProgram(p);
    GLint ok = 0;
    glGetProgramiv(p, GL_LINK_STATUS, &ok);
    if (!ok) {
        char log[4096] = {0};
        glGetProgramInfoLog(p, sizeof(log) - 1, NULL, log);
        fprintf(stderr, "program link failed:\n%s\n", log);
        fail("program link");
    }
    return p;
}

/* ---- shaders ---------------------------------------------------------- */

static const char *VS_FULLSCREEN =
    "#version 300 es\n"
    "void main() {\n"
    "  vec2 p = vec2((gl_VertexID == 1) ? 3.0 : -1.0, (gl_VertexID == 2) ? 3.0 : -1.0);\n"
    "  gl_Position = vec4(p, 0.0, 1.0);\n"
    "}\n";

static const char *FS_HEAVY =
    "#version 300 es\n"
    "precision highp float;\n"
    "uniform sampler2D uPrev;\n"
    "uniform vec2 uRes;\n"
    "uniform float uTime;\n"
    "out vec4 oOut;\n"
    "void main() {\n"
    "  vec2 uv = gl_FragCoord.xy / uRes;\n"
    "  vec3 acc = texture(uPrev, uv).rgb + 0.001;\n"
    "  vec2 p = uv * 2.0 - 1.0;\n"
    "  for (int i = 0; i < 24; i++) {\n"
    "    float fi = float(i) + 1.0;\n"
    "    p += vec2(sin(p.y * fi + uTime), cos(p.x * fi - uTime)) * 0.04;\n"
    "    float d = length(p);\n"
    "    acc += vec3(sqrt(d + fi) * 0.02, sin(d * fi) * 0.5, cos(d * fi * 0.7) * 0.5);\n"
    "    acc = normalize(acc) * (0.85 + 0.15 * sin(fi + uTime));\n"
    "  }\n"
    "  oOut = vec4(clamp(acc * 0.5 + 0.5, 0.0, 1.0), 1.0);\n"
    "}\n";

static const char *VS_CUBES =
    "#version 300 es\n"
    "layout(location = 0) in vec3 aPos;\n"
    "layout(location = 1) in vec3 aInst;\n"
    "uniform float uTime;\n"
    "void main() {\n"
    "  float t = uTime * 0.5 + aInst.x * 6.2831;\n"
    "  float c = cos(t), s = sin(t);\n"
    "  mat3 rot = mat3(c, 0.0, s, 0.0, 1.0, 0.0, -s, 0.0, c);\n"
    "  vec3 p = rot * (aPos * 0.08);\n"
    "  vec3 off = vec3(cos(aInst.y * 6.2831), sin(aInst.y * 6.2831), sin(aInst.z * 3.1415)) * 0.8;\n"
    "  gl_Position = vec4(p + off, 1.0);\n"
    "}\n";

static const char *FS_CUBES =
    "#version 300 es\n"
    "precision highp float;\n"
    "uniform float uTime;\n"
    "out vec4 oOut;\n"
    "void main() {\n"
    "  oOut = vec4(fract(uTime * 0.1), 0.6, 0.9, 1.0);\n"
    "}\n";

/* ---- EGL -------------------------------------------------------------- */

static EGLDisplay egl_dpy;
static EGLContext egl_ctx;
static EGLSurface egl_surf = EGL_NO_SURFACE;

static void init_egl(void)
{
    g_where = "egl";
    PFNEGLGETPLATFORMDISPLAYEXTPROC get_platform_display =
        (PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");

    const char *plat_name = "unknown";
    if (get_platform_display) {
        egl_dpy = get_platform_display(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
        plat_name = "surfaceless";
    }
    if (!egl_dpy || egl_dpy == EGL_NO_DISPLAY) {
        egl_dpy = eglGetDisplay(EGL_DEFAULT_DISPLAY);
        plat_name = "default";
    }
    if (egl_dpy == EGL_NO_DISPLAY)
        fail("no EGL display");

    EGLint major = 0, minor = 0;
    if (!eglInitialize(egl_dpy, &major, &minor))
        fail("eglInitialize");

    EGLint cfg_attr[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
        EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
        EGL_NONE
    };
    EGLConfig cfg;
    EGLint ncfg = 0;
    if (!eglChooseConfig(egl_dpy, cfg_attr, &cfg, 1, &ncfg))
        fail("eglChooseConfig");
    if (ncfg < 1) {
        /* surfaceless platforms may have no pbuffer-capable config; relax surface type */
        EGLint cfg_attr2[] = {
            EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
            EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
            EGL_NONE
        };
        if (!eglChooseConfig(egl_dpy, cfg_attr2, &cfg, 1, &ncfg) || ncfg < 1)
            fail("eglChooseConfig (relaxed)");
    }

    eglBindAPI(EGL_OPENGL_ES_API);

    EGLint ctx_attr[] = { EGL_CONTEXT_MAJOR_VERSION, 3, EGL_CONTEXT_MINOR_VERSION, 2,
                          EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
    egl_ctx = eglCreateContext(egl_dpy, cfg, EGL_NO_CONTEXT, ctx_attr);
    if (egl_ctx == EGL_NO_CONTEXT) {
        EGLint ctx_attr3[] = { EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
        egl_ctx = eglCreateContext(egl_dpy, cfg, EGL_NO_CONTEXT, ctx_attr3);
    }
    if (egl_ctx == EGL_NO_CONTEXT)
        fail("eglCreateContext");

    /* pbuffer surface where supported; otherwise a truly surfaceless context */
    EGLint pb_attr[] = { EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE };
    egl_surf = eglCreatePbufferSurface(egl_dpy, cfg, pb_attr);
    if (egl_surf == EGL_NO_SURFACE) {
        egl_surf = EGL_NO_SURFACE;
        if (!eglMakeCurrent(egl_dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, egl_ctx))
            fail("eglMakeCurrent (surfaceless)");
    } else if (!eglMakeCurrent(egl_dpy, egl_surf, egl_surf, egl_ctx)) {
        fail("eglMakeCurrent (pbuffer)");
    }

    printf("EGL\tplatform=%s version=%d.%d vendor=%s\n", plat_name, major, minor,
           eglQueryString(egl_dpy, EGL_VENDOR) ? eglQueryString(egl_dpy, EGL_VENDOR) : "?");
    printf("GL\tvendor=%s\n", glGetString(GL_VENDOR));
    printf("GL\trenderer=%s\n", glGetString(GL_RENDERER));
    printf("GL\tversion=%s\n", glGetString(GL_VERSION));
    printf("GL\tshading=%s\n", glGetString(GL_SHADING_LANGUAGE_VERSION));
}

/* ---- resources -------------------------------------------------------- */

struct stage {
    GLuint fbo[2];
    GLuint tex[2];
    int    size;
};

static struct stage make_stage(int size)
{
    struct stage s = { {0,0}, {0,0}, size };
    for (int i = 0; i < 2; i++) {
        glGenTextures(1, &s.tex[i]);
        glBindTexture(GL_TEXTURE_2D, s.tex[i]);
        glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, size, size);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_REPEAT);

        glGenFramebuffers(1, &s.fbo[i]);
        glBindFramebuffer(GL_FRAMEBUFFER, s.fbo[i]);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, s.tex[i], 0);
        if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE)
            fail("FBO incomplete");
    }
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    return s;
}

int main(int argc, char **argv)
{
    int duration = 30, W = 1280, H = 720, passes = 4, instances = 4096;
    int readback_every = 100;   /* glReadPixels every N frames; 0 = off */

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--duration") && i + 1 < argc) duration = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--w") && i + 1 < argc) W = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--h") && i + 1 < argc) H = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--passes") && i + 1 < argc) passes = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--instances") && i + 1 < argc) instances = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--readback") && i + 1 < argc) readback_every = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--help")) {
            printf("usage: %s [--duration s] [--w px] [--h px] [--passes n] [--instances n] [--readback n]\n", argv[0]);
            return 0;
        }
    }
    if (duration < 1) duration = 1;
    if (passes < 1) passes = 1;
    if (passes > 4) passes = 4;

    printf("START\t%s duration=%d target=%dx%d passes=%d instances=%d readback=%d\n",
           argv[0], duration, W, H, passes, instances, readback_every);
    fflush(stdout);

    init_egl();
    g_where = "resources";

    /* main target */
    GLuint main_tex, main_fbo;
    glGenTextures(1, &main_tex);
    glBindTexture(GL_TEXTURE_2D, main_tex);
    glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, W, H);
    glGenFramebuffers(1, &main_fbo);
    glBindFramebuffer(GL_FRAMEBUFFER, main_fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, main_tex, 0);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE)
        fail("main FBO incomplete");

    struct stage st[4];
    for (int i = 0; i < passes; i++) st[i] = make_stage(1024);

    GLuint vs_fs = compile_shader(GL_VERTEX_SHADER, VS_FULLSCREEN);
    GLuint fs_heavy = compile_shader(GL_FRAGMENT_SHADER, FS_HEAVY);
    GLuint prog_heavy = link_program(vs_fs, fs_heavy);
    GLuint vs_cube = compile_shader(GL_VERTEX_SHADER, VS_CUBES);
    GLuint fs_cube = compile_shader(GL_FRAGMENT_SHADER, FS_CUBES);
    GLuint prog_cube = link_program(vs_cube, fs_cube);

    GLint uPrev = glGetUniformLocation(prog_heavy, "uPrev");
    GLint uRes = glGetUniformLocation(prog_heavy, "uRes");
    GLint uTimeH = glGetUniformLocation(prog_heavy, "uTime");
    GLint uTimeC = glGetUniformLocation(prog_cube, "uTime");

    /* unit cube (36 verts) + instanced attribute buffer */
    static const float cube[] = {
        -1,-1,-1,  1,-1,-1,  1, 1,-1,  -1,-1,-1,  1, 1,-1, -1, 1,-1,
        -1,-1, 1,  1,-1, 1,  1, 1, 1,  -1,-1, 1,  1, 1, 1, -1, 1, 1,
        -1,-1,-1, -1,-1, 1, -1, 1, 1, -1,-1,-1, -1, 1, 1, -1, 1,-1,
         1,-1,-1,  1,-1, 1,  1, 1, 1,   1,-1,-1,  1, 1, 1,  1, 1,-1,
        -1,-1,-1,  1,-1,-1,  1,-1, 1,  -1,-1,-1,  1,-1, 1, -1,-1, 1,
        -1, 1,-1,  1, 1,-1,  1, 1, 1,  -1, 1,-1,  1, 1, 1, -1, 1, 1,
    };
    GLuint vbo, ibo;
    glGenBuffers(1, &vbo);
    glBindBuffer(GL_ARRAY_BUFFER, vbo);
    glBufferData(GL_ARRAY_BUFFER, sizeof(cube), cube, GL_STATIC_DRAW);

    float *inst = malloc(sizeof(float) * 3 * instances);
    for (int i = 0; i < instances; i++) {
        inst[i * 3 + 0] = (float)(i % 97) / 97.0f;
        inst[i * 3 + 1] = (float)((i * 31) % 211) / 211.0f;
        inst[i * 3 + 2] = (float)((i * 17) % 43) / 43.0f;
    }
    glGenBuffers(1, &ibo);
    glBindBuffer(GL_ARRAY_BUFFER, ibo);
    glBufferData(GL_ARRAY_BUFFER, sizeof(float) * 3 * instances, inst, GL_STATIC_DRAW);

    GLuint vao;
    glGenVertexArrays(1, &vao);
    glBindVertexArray(vao);
    glBindBuffer(GL_ARRAY_BUFFER, vbo);
    glEnableVertexAttribArray(0);
    glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, 0, 0);
    glBindBuffer(GL_ARRAY_BUFFER, ibo);
    glEnableVertexAttribArray(1);
    glVertexAttribPointer(1, 3, GL_FLOAT, GL_FALSE, 0, 0);
    glVertexAttribDivisor(1, 1);
    glBindVertexArray(0);

    unsigned char *pix = NULL;
    if (readback_every > 0) {
        pix = malloc((size_t)W * H * 4);
        if (!pix) readback_every = 0;
    }

    printf("RES\tfbo_bytes=%d passes=%d main=%dx%d\n",
           passes * 1024 * 1024 * 4, passes, W, H);
    fflush(stdout);

    /* ---- render loop ---- */
    g_where = "loop";
    double t0 = now_ms();
    double next_stat = t0 + 5000.0;
    long frames = 0, frames_iv = 0;
    double sum_iv = 0.0, min_iv = 1e9, max_iv = 0.0;
    double sum_all = 0.0;
    long gl_errs = 0;
    int done = 0;

    while (!done) {
        double f0 = now_ms();
        float t = (float)((f0 - t0) / 1000.0);

        /* pass chain: ping-pong heavy shader */
        for (int p = 0; p < passes; p++) {
            int src = p % 2, dst = (p + 1) % 2;
            glBindFramebuffer(GL_FRAMEBUFFER, st[p].fbo[dst]);
            glViewport(0, 0, 1024, 1024);
            glUseProgram(prog_heavy);
            glActiveTexture(GL_TEXTURE0);
            glBindTexture(GL_TEXTURE_2D, st[p].tex[src]);
            glUniform1i(uPrev, 0);
            glUniform2f(uRes, 1024.0f, 1024.0f);
            glUniform1f(uTimeH, t + p * 0.7f);
            glDrawArrays(GL_TRIANGLES, 0, 3);
        }

        /* main target: instanced geometry + final heavy composite */
        glBindFramebuffer(GL_FRAMEBUFFER, main_fbo);
        glViewport(0, 0, W, H);
        glClearColor(0.02f, 0.02f, 0.05f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT);

        glUseProgram(prog_cube);
        glUniform1f(uTimeC, t);
        glBindVertexArray(vao);
        glDrawArraysInstanced(GL_TRIANGLES, 0, 36, instances);
        glBindVertexArray(0);

        glUseProgram(prog_heavy);
        glActiveTexture(GL_TEXTURE0);
        glBindTexture(GL_TEXTURE_2D, st[0].tex[0]);
        glUniform1i(uPrev, 0);
        glUniform2f(uRes, (float)W, (float)H);
        glUniform1f(uTimeH, t);
        glEnable(GL_BLEND);
        glBlendFunc(GL_SRC_ALPHA, GL_ONE);
        glDrawArrays(GL_TRIANGLES, 0, 3);
        glDisable(GL_BLEND);

        if (readback_every > 0 && (frames % readback_every) == 0) {
            glBindFramebuffer(GL_FRAMEBUFFER, main_fbo);
            glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE, pix);
        }

        glFinish();   /* wait for real completion */

        GLenum err = glGetError();
        if (err != GL_NO_ERROR) {
            gl_errs++;
            fprintf(stderr, "GLERROR 0x%04x at frame %ld t=%.1f\n", (unsigned)err, frames, t);
        }

        double f1 = now_ms();
        double dt = f1 - f0;
        frames++;
        frames_iv++;
        sum_iv += dt;
        sum_all += dt;
        if (dt < min_iv) min_iv = dt;
        if (dt > max_iv) max_iv = dt;

        if (f1 >= next_stat) {
            double el = (f1 - t0) / 1000.0;
            double fps = frames_iv * 1000.0 / (sum_iv > 0 ? sum_iv : 1.0);
            printf("STAT\telapsed=%.1f\tframes=%ld\tfps=%.2f\tavg_ms=%.2f\tmin_ms=%.2f\tmax_ms=%.2f\tgl_errs=%ld\n",
                   el, frames, fps, sum_iv / frames_iv, min_iv, max_iv, gl_errs);
            fflush(stdout);
            next_stat += 5000.0;
            frames_iv = 0; sum_iv = 0; min_iv = 1e9; max_iv = 0;
        }

        if (t >= duration) done = 1;
    }

    double total_s = (now_ms() - t0) / 1000.0;
    printf("SUMMARY\tframes=%ld\ttotal_s=%.2f\tavg_fps=%.2f\tavg_frame_ms=%.2f\tgl_errs=%ld\n",
           frames, total_s, frames / total_s, sum_all / frames, gl_errs);
    fflush(stdout);

    glUseProgram(0);
    glBindVertexArray(0);
    eglMakeCurrent(egl_dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    if (egl_ctx != EGL_NO_CONTEXT) eglDestroyContext(egl_dpy, egl_ctx);
    if (egl_surf != EGL_NO_SURFACE) eglDestroySurface(egl_dpy, egl_surf);
    eglTerminate(egl_dpy);

    if (gl_errs) return 3;
    printf("DONE\tclean\n");
    return 0;
}
