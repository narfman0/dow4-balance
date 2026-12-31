/* Squad fights by the game's own combat rules, 16 ticks a second. Structs W (weapon), U (unit) and G (the few constants
   that the game's code does not tell) come from battle.py, which writes layout.h. No number here is tuned per unit. */
#include <math.h>
#include <stdint.h>
#include <string.h>
#include "layout.h"

#define SQ 64
#define MW 40
#define EV 1024
#define DT 0.0625f
#define PI 3.14159265f
#define CL(x) ((x) < 0 ? 0 : (x) > 1 ? 1 : (x))
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define MAX(a, b) ((a) > (b) ? (a) : (b))
enum { RANGED = 0, MELEE = 1 };
enum { SHOOT = 0, BREAK = 1, BEAM = 2 };

typedef struct {
    const W *w; uint32_t mask; int own;                /* own: the vehicle that carries it, -1 = the squad */
    int cur, poss, last;                               /* target it may fire at, target it knows, target it hit last tick */
    float ang; int setup, wasmoving;
    int cstart, cdetach, cstarted, charged, chosen;    /* charge */
    int bact, bidx, bdelay, bcool, btried, bars;       /* burst */
} Wi;

typedef struct {
    const U *u; int side, n, N, nw; uint32_t live, pend;
    float x, y, dx, dy, vx, vy, speed, R, ox[MEM], oy[MEM];
    float hp, base, max, pool, pmax, xp, dmg; int lvl;
    int moving, charging, tgt, expl, bind, nbound, incodi, codisince, active[MEM], down[MEM];
    float ramp; int died, regrow, calm, leap;
    int radium, arc, reveal, vis, killer;
    float admg, ataken, soft; int swept;               /* what areas of its own side add to the damage it deals and takes, armour an enemy's area takes away; its next blow all round */
    Wi w[MW];
} S;

typedef struct { int t, src, tsq, tm; float x, y; const float *ex; } Ev;   /* ex: radius, impact, blast, ap, savepen, force, forcemode, eff[10] */
typedef struct { S s[SQ]; int n, t; uint32_t z, w; Ev e[EV]; int ne; const G *g; } F;

static float rnd(F *f) {
    f->z = 36969 * (f->z & 0xffff) + (f->z >> 16); f->w = 18000 * (f->w & 0xffff) + (f->w >> 16);
    return (float)((double)(uint32_t)((f->z << 16) + f->w) / 4294967295.0);
}
static int rint_(F *f, int lo, int hi) { if (lo >= hi) return lo; return lo + (int)(rnd(f) * 0.999999f * (hi - lo + 1)); }
static float adiff(float a, float b) { float d = fmodf(a - b, 2 * PI); if (d > PI) d -= 2 * PI; if (d < -PI) d += 2 * PI; return d; }

static float seg(const S *s, int i) { return s->N > 1 ? (i >= s->N - 1 ? s->u->first : i * s->u->first / (s->N - 1)) : 0; }   /* share of health at which only i are left */

static void layout(F *f, S *s) {
    float sum = 0; int k = 0; const U *u = s->u;
    for (int m = 0; m < s->N; m++) if (s->live >> m & 1) { float r = u->rad[m] * (u->vehicle && s->N == 1 ? 1 : u->spc[m]); sum += r * r; }
    s->R = s->n == 1 ? 0 : MIN(sqrtf(1.2f * sum), f->g->maxradius);
    for (int m = 0; m < s->N; m++) if (s->live >> m & 1) {
        if (s->n == 1) { s->R = MAX(1, u->rad[m]); s->ox[m] = s->oy[m] = 0; break; }
        float d = 1.16f * u->rad[m] * u->spc[m] * 0.525f, a = k * 2.39996f, r = d * sqrtf(k + 0.3f); k++;
        s->ox[m] = r * cosf(a); s->oy[m] = r * sinf(a);
    }
}

/* one hit: on member m, or on the whole squad when m < 0 */
static float hurt(F *f, int a, int v, int m, float dmg, float ap, float sp, int melee, int roll) {
    S *s = &f->s[v]; const U *u = s->u;
    if (s->n < 1 || s->hp <= 0 || dmg <= 0) return 0;
    if (m >= 0 && (!(s->live >> m & 1) || (s->pend >> m & 1))) return 0;
    float k = 1, sv = u->save * (1 - CL(sp)), sm = 1;
    if (melee == 1) k = (u->specialist ? 0.7f : 1) * u->meleetaken;
    if (sv > 0) { if (roll) { if (sv > rnd(f)) return 0; } else sm = 1 - sv; }
    float arm = u->armor - s->soft - (s->radium > f->t ? 1 : 0) - (s->arc > f->t ? 5 : 0);
    float red = CL(MAX(0, arm - MAX(0, ap)) * 0.08f);
    k *= MIN(sm, 1 - red) * u->incoming * (1 + s->ataken) * (s->vis < 3 ? 1 + u->hidmod : 1);
    float d = dmg * MAX(k, 0.1f), got = 0, lim = 0;
    if (m >= 0) { int n = s->n - __builtin_popcount(s->pend); if (n >= 1) lim = s->max * seg(s, n - 1); }
    if (s->pool > 0) { float p = MIN(s->pool, d); s->pool -= p; d -= p; got += p; }
    if (d > 0) {
        lim = MIN(s->hp, lim); float x = MIN(s->hp - lim, d); s->hp -= x; got += x;
        if (m >= 0 && s->hp <= lim) s->pend |= 1u << m;
    }
    if (got > 0 && a >= 0) { f->s[a].xp += got; s->killer = a; }
    return got;
}

static void contempt(S *s, float a) { if (s->pmax > 0) s->pool = MIN(s->pmax, s->pool + a); }

static void push(F *f, int src, int tsq, int tm, float x, float y, const float *ex, int at) {
    if (f->ne < EV) f->e[f->ne++] = (Ev){at, src, tsq, tm, x, y, ex};
}

static void react(F *f, S *s, int m, float px, float py, float disp) {
    const U *u = s->u; if (u->vehicle || u->noreact) return;
    if (disp > u->stumble[m]) s->down[m] = MAX(s->down[m], f->t + (int)(f->g->knockdown * 16));
    else if (disp > u->react[m]) s->down[m] = MAX(s->down[m], f->t + (int)(f->g->knockdown * 8));
}

static void explode(F *f, Ev *e) {
    const float *x = e->ex; float R = x[0]; int side = f->s[e->src].side;
    for (int v = 0; v < f->n; v++) {
        S *s = &f->s[v]; if (s->side == side || s->n < 1) continue;
        float far = R + s->R + 12, qx = s->x - e->x, qy = s->y - e->y; if (qx * qx + qy * qy > far * far && x[6] != 0) continue;
        uint32_t in = 0; float fx[MEM];
        for (int m = 0; m < s->N; m++) if (s->live >> m & 1) {
            float ax = qx + s->ox[m], ay = qy + s->oy[m], d = sqrtf(ax * ax + ay * ay); fx[m] = d;
            if (d <= R + s->u->rad[m]) in |= 1u << m;
            if (x[5] > 0) {
                float k = x[6] == 1 ? d < R : x[6] == 2 ? (d < R ? MAX(0, x[5] - d) / x[5] : 0) : x[6] == 3 ? CL(1 - d / R) : MAX(0, x[5] - d) / x[5];
                if (k > 0) react(f, s, m, 0, 0, x[5] * k / s->u->mass[m]);
            }
        }
        if (!in) continue;
        float eff = x[7 + (int)s->u->tag]; int skip = -1;
        if (v == e->tsq && e->tm >= 0 && x[1] > 0) { hurt(f, e->src, v, e->tm, x[1] * eff, x[3], x[4], 0, 1); skip = e->tm; }
        if (x[2] > 0) for (int m = 0; m < s->N; m++) if ((in >> m & 1) && m != skip) hurt(f, e->src, v, m, x[2] * eff, x[3], x[4], 0, 0);
    }
}

static void wpos(const S *s, const Wi *w, float *x, float *y) { *x = s->x; *y = s->y; if (w->own >= 0) { *x += s->ox[w->own]; *y += s->oy[w->own]; } }

static int candidate(const S *v, float x, float y) {        /* living member next to die, then nearest */
    int b = -1; float bo = 1e9f, bd = 1e9f;
    for (int m = 0; m < v->N; m++) if ((v->live >> m & 1) && !(v->pend >> m & 1)) {
        float dx = v->x + v->ox[m] - x, dy = v->y + v->oy[m] - y, d = dx * dx + dy * dy, o = v->u->order[m];
        if (o < bo || (o == bo && d < bd)) { bo = o; bd = d; b = m; }
    }
    return b;
}

static void resetcharge(Wi *w) { w->cstarted = w->charged = 0; w->chosen = -1; w->cdetach = 0; }
static int bdelay(F *f, const W *w, int i) { return rint_(f, (int)w->bmin[i], (int)w->bmax[i]); }
static void resetburst(Wi *w) { w->bact = 0; w->bidx = 0; w->bdelay = 0; w->bcool = 0; }
static void advance(F *f, Wi *w) { if (++w->bidx < (int)w->w->nburst) { w->bcool = 0; w->bdelay = bdelay(f, w->w, w->bidx); } else resetburst(w); }

/* the gates between having a target and firing: arc, set-up, charge, burst. 0 = no shot, else barrels that fire */
static int gates(F *f, S *s, Wi *wi, int v) {
    const W *w = wi->w; S *t = &f->s[v]; float x, y; wpos(s, wi, &x, &y);
    if (w->aim == 1) {
        float want = atan2f(t->y - y, t->x - x), face = atan2f(s->dy, s->dx) + w->mount * PI / 180;
        float off = adiff(want, face + wi->ang), lim = w->aimcone >= 360 ? 1e9f : w->aimcone * PI / 360, step = w->aimspeed * PI / 180 * DT;
        int ok = fabsf(off) <= w->cone * PI / 360 + t->R / MAX(4, hypotf(t->x - x, t->y - y)) * (t->n > 1 ? 0.5f : 0);
        wi->ang += MAX(-step, MIN(step, off)); wi->ang = lim < 1e8f ? MAX(-lim, MIN(lim, wi->ang)) : adiff(wi->ang, 0);
        if (!ok) return 0;
    }
    if (w->setup > 0 && (s->moving || f->t < wi->setup)) return 0;
    if (w->charge > 0) {
        int busy = wi->bact;
        if (wi->chosen != -1 && wi->chosen != v && !busy) { resetcharge(wi); return 0; }
        if (!wi->charged) {
            if (!wi->cstarted) { wi->cstarted = 1; wi->chosen = v; wi->cstart = wi->cdetach = f->t; return 0; }
            wi->cdetach = f->t;
            if (f->t - wi->cstart >= (int)w->charge) { wi->cstarted = 0; wi->charged = 1; } else return 0;
        }
    }
    if (w->nburst < 1) return 1;
    wi->btried = 1;
    if (!wi->bact) { if (wi->bcool > 0) return 0; wi->bact = 1; wi->bidx = 0; wi->bdelay = bdelay(f, w, 0); }
    int i = wi->bidx, n = MAX(1, (int)w->bars[i]);
    if ((int)w->btype[i] == BEAM) { if (wi->bdelay > 0) return n; advance(f, wi); return 0; }
    if (wi->bdelay > 0) return 0;
    advance(f, wi); return (int)w->btype[i] == SHOOT ? n : 0;
}

static void fire(F *f, int a, Wi *wi, int n, int bars) {
    S *s = &f->s[a]; const W *w = wi->w; int v = wi->cur; S *t = &f->s[v]; float x, y; wpos(s, wi, &x, &y);
    float dx = t->x - x, dy = t->y - y, d = sqrtf(dx * dx + dy * dy); int miss = 0, tag = (int)t->u->tag;
    if (w->hashit) {
        float acc = w->hit[(int)t->u->size];
        if (!w->hitdist) miss = rnd(f) > acc;
        else { float k = CL(d / (25 * t->R)); if (k < 0.1f) k = 0; miss = k > 0 && rnd(f) <= k && rnd(f) > acc; }
    }
    if (n > 0 && w->reveal > 0) s->reveal = MAX(s->reveal, f->t + (int)(w->reveal * 16));
    for (int b = 0; b < bars; b++) {
        if (w->proj) {
            for (int k = 0; k < (wi->own >= 0 ? MIN(1, n) : n); k++) {
                int m = candidate(t, x, y); if (m < 0) return;
                float ex = t->x + t->ox[m], ey = t->y + t->oy[m], r = 0, far = rnd(f) > w->hitprec ? 1 : 1 - w->hitprec;
                if (miss) r = w->missmin + rnd(f) * MAX(0, w->missmax - w->missmin) * far; else if (w->hitmax > 0) r = rnd(f) * w->hitmax * far;
                float an = rnd(f) * 2 * PI; ex += r * cosf(an); ey += r * sinf(an);
                float sp = w->speed0 + rnd(f) * (w->speed1 - w->speed0), fl = hypotf(ex - x, ey - y) / MAX(1, sp) * 16;
                if (w->flight > 0) fl = w->flight;
                push(f, a, v, miss ? -1 : m, ex, ey, w->ex, f->t + MAX(1, (int)ceilf(fl)) + 2);
            }
        } else if (w->damage > 0 && !miss && n > 0) {
            float q = w->damage * w->eff[tag] * (s->dmg + s->admg) * (s->moving ? w->movmod : 1), got;
            if (w->dps) { if (w->intomelee && t->nbound > 0) q *= 0.7f; got = hurt(f, a, v, -1, q * n, w->ap, w->savepen, 0, 0); if (got > 0) wi->last = v; }
            else { int m = candidate(t, x, y); if (m >= 0) { got = hurt(f, a, v, m, q, w->ap, w->savepen, 0, 1); if (w->reaction > 0) react(f, t, m, 0, 0, w->reaction); } }
        }
        if (w->arad > 0) {                                      /* flame or beam: a cone from the weapon */
            float bx = dx, by = dy, bd = 1e9f;
            for (int m = 0; m < t->N; m++) if (t->live >> m & 1) { float ax = t->x + t->ox[m] - x, ay = t->y + t->oy[m] - y, q = ax * ax + ay * ay; if (q < bd) { bd = q; bx = ax; by = ay; } }
            float L = sqrtf(bx * bx + by * by) + 1e-4f, half = w->acone * PI / 360, R = w->arad; bx /= L; by /= L;
            for (int o = 0; o < f->n; o++) {
                S *q = &f->s[o]; if (q->side == s->side || q->n < 1) continue;
                for (int m = 0; m < q->N; m++) if (q->live >> m & 1) {
                    float ax = q->x + q->ox[m] - x, ay = q->y + q->oy[m] - y, r = q->u->rad[m], l = sqrtf(ax * ax + ay * ay);
                    if (l > R + r) continue;
                    if (l > r) { float an = acosf(MAX(-1, MIN(1, (ax * bx + ay * by) / l))); if (an > half + asinf(MIN(1, r / l))) continue; }
                    hurt(f, a, o, m, w->ablast * (s->dmg + s->admg) * w->aeff[(int)q->u->tag], w->aap, w->asp, 0, 0);
                }
            }
        }
        if (!miss && n > 0) { if (w->debuff == 1) t->radium = f->t + (int)w->debufft; else if (w->debuff >= 2) t->arc = f->t + (int)w->debufft; }
    }
}

static float reach(const S *a, const S *b) { return a->u->melee + 4 * a->ramp + a->R + b->R; }

static void targets(F *f, int a) {
    S *s = &f->s[a]; const U *u = s->u; float face = atan2f(s->dy, s->dx);
    int st = (s->moving ? 2 : 1) | (u->vehicle && s->incodi ? 4 : 0) | (u->vehicle && s->charging ? 8 : 0), mover = 0;
    for (int pass = 0; pass < 2; pass++) for (int i = 0; i < s->nw; i++) {
        Wi *wi = &s->w[i]; const W *w = wi->w; int on = (((int)w->en) & st) == st;
        if (pass == 0) wi->cur = wi->poss = -1;
        if (pass == 0 ? !on : on || mover || !(((int)w->en) & 1) || w->type == MELEE) continue;
        float x, y, bs = 1e30f; int b = -1; wpos(s, wi, &x, &y);
        for (int v = 0; v < f->n; v++) {
            S *t = &f->s[v]; if (t->side == s->side || t->n < 1 || t->hp <= 0 || t->vis < 2) continue;
            float dx = t->x - x, dy = t->y - y, d = sqrtf(dx * dx + dy * dy), sc;
            if (w->type == MELEE) { d = hypotf(t->x - s->x, t->y - s->y); if (d > reach(s, t) + (w->rmax > 0 ? w->rmax - u->melee : 0)) continue; sc = d; }
            else {
                if (d > w->rmax || d < w->rmin) continue;
                sc = d; float an = atan2f(dy, dx);
                if (w->aim == 1) {
                    float h = (w->aimcone + w->cone) * 0.5f;
                    if (w->aimcone < 360 && h < 180 && fabsf(adiff(an, face + w->mount * PI / 180)) * 180 / PI > h) continue;
                    if (w->aimcone >= 360 || h < 180) sc += fabsf(adiff(an, face + w->mount * PI / 180 + wi->ang)) * 180 / PI;
                } else if (w->aim == 2 && (u->vehicle || s->moving) && w->cone < 360) {
                    float slack = t->n > 1 ? atan2f(t->R * 0.7f, MAX(1, d)) * 180 / PI : 0;
                    if (fabsf(adiff(an, face + w->mount * PI / 180)) * 180 / PI > w->cone * 0.5f + slack) continue;
                }
                if (wi->last == v) sc -= 10;
            }
            if (v == s->expl) sc = -1e20f;
            if (sc < bs) { bs = sc; b = v; }
        }
        wi->poss = b; wi->cur = pass == 0 ? b : -1;
        if (pass == 0 && w->type == RANGED && ((int)w->en & 2) && b >= 0) mover = 1;
    }
}

static int nfire(F *f, S *s, Wi *wi) {
    const W *w = wi->w; if (wi->own >= 0) return s->live >> wi->own & 1;
    if (w->single) return 1;
    if (s->incodi || (s->charging && !s->u->shootcharge)) return 0;
    int n = 0; for (int m = 0; m < s->N; m++) if ((wi->mask >> m & 1) && (s->live >> m & 1) && s->down[m] <= f->t) n++;
    return n;
}

static void attack(F *f, int a) {
    S *s = &f->s[a];
    for (int i = 0; i < s->nw; i++) {
        Wi *wi = &s->w[i]; const W *w = wi->w; wi->btried = 0;
        if (wi->own >= 0 && !(s->live >> wi->own & 1)) continue;
        if (!wi->mask) continue;
        if (w->charge > 0 && wi->cstarted && f->t - wi->cdetach > 3) resetcharge(wi);
        if (wi->bdelay > 0) wi->bdelay--;
        if (wi->bcool > 0 && --wi->bcool < 1) resetburst(wi);
        if (w->setup > 0) { if (s->moving) wi->wasmoving = 1; else if (wi->wasmoving) { wi->wasmoving = 0; wi->setup = f->t + (int)w->setup; } }
        if (w->type == MELEE) {
            if (!s->incodi || wi->poss < 0) continue;
            int v = s->expl >= 0 && f->s[s->expl].n > 0 && hypotf(f->s[s->expl].x - s->x, f->s[s->expl].y - s->y) <= reach(s, &f->s[s->expl]) ? s->expl : wi->poss;
            S *t = &f->s[v]; int n = 0;
            for (int m = 0; m < s->N; m++) if ((wi->mask >> m & 1) && (s->live >> m & 1) && s->active[m] <= f->t && s->down[m] <= f->t) n++;
            if (!n) continue;
            /* every member hits the ordered target, and also the squad it is in contact with if that one attacks this squad */
            float all = 0; int hit[SQ]; float part[SQ]; int c = 0;
            for (int o = 0; o < f->n; o++) { S *q = &f->s[o]; if (q->side == s->side || q->n < 1 || !(o == v || (q->incodi && q->bind == a)) || hypotf(q->x - s->x, q->y - s->y) > reach(s, q)) continue; hit[c] = o; part[c++] = q->n; all += q->n; }
            for (int i = 0; i < c; i++) hurt(f, a, hit[i], -1, w->damage * n * (hit[i] == v ? 1 : f->g->contact * part[i] / all) * w->eff[(int)f->s[hit[i]].u->tag] * (s->dmg + s->admg) * (s->moving ? w->movmod : 1), w->ap, w->savepen, 1, 0);
            continue;
        }
        int last = wi->last; wi->last = -1;
        if (wi->cur >= 0) {
            int n = nfire(f, s, wi), b = n > 0 || w->nburst > 0 ? gates(f, s, wi, wi->cur) : 0;
            if (b && n > 0) fire(f, a, wi, n, b);
            if (w->charge > 0 && !w->keep && wi->charged && !wi->bact) resetcharge(wi);
        }
        (void)last;
        if (w->nburst > 0 && wi->bact && !wi->btried && wi->bdelay < 1 && wi->bcool < 1) wi->bcool = (int)w->breset;
    }
}

static int nearest(F *f, int a, float *bd) {
    S *s = &f->s[a]; int b = -1; *bd = 1e18f;
    for (int v = 0; v < f->n; v++) { S *t = &f->s[v]; if (t->side == s->side || t->n < 1 || t->vis < 2) continue; float d = hypotf(t->x - s->x, t->y - s->y); if (d < *bd) { *bd = d; b = v; } }
    return b;
}

static int pick(F *f, int a) {
    S *s = &f->s[a]; float d;
    for (int k = 0; k < 2; k++) for (int i = 0; i < s->nw; i++) {
        Wi *w = &s->w[i]; if (w->w->type != (k == 0 ? MELEE : RANGED) || w->cur < 0) continue;
        if (w->own >= 0 && !(s->live >> w->own & 1)) continue;
        return w->cur;
    }
    if (s->expl >= 0 && f->s[s->expl].n > 0 && f->s[s->expl].vis > 1) return s->expl;
    if (s->killer >= 0 && f->s[s->killer].n > 0 && f->s[s->killer].vis > 1) return s->killer;
    int b = nearest(f, a, &d); return d <= s->u->vision ? b : -1;
}

static void steer(F *f, S *s, float gx, float gy, int go, float stop) {
    const U *u = s->u; float dx = gx - s->x, dy = gy - s->y, d = sqrtf(dx * dx + dy * dy), v = u->run;
    int up = 0; for (int m = 0; m < s->N; m++) if ((s->live >> m & 1) && s->down[m] <= f->t) up++;
    if (go && d > 0.05f && up) {
        dx /= d; dy /= d; if (s->charging) v = u->vehicle ? u->run + u->chargeadd : u->charge;
        if (!u->vehicle) { s->dx = dx; s->dy = dy; s->speed = MIN(v, d / DT); }
        else {
            float have = atan2f(s->dy, s->dx), off = adiff(atan2f(dy, dx), have), aoff = fabsf(off) * 180 / PI;
            float rate = MIN(aoff * u->turnprop + u->turnflat, u->turnmax) * PI / 180 * DT, tn = MAX(-rate, MIN(rate, off));
            s->dx = cosf(have + tn); s->dy = sinf(have + tn);
            float k = CL((aoff - u->v0) / (u->vmax - u->v0)), want = (3 - 2 * k) * k * k * v;
            if (stop >= 0) want = MIN(want, sqrtf(2 * MAX(0, d - stop) * u->dec) + 0.1f);
            s->speed += MAX(-u->dec * DT, MIN(u->acc * DT, want - s->speed));
        }
    } else s->speed = u->vehicle ? MAX(0, s->speed - u->dec * DT) : 0;
    s->vx = s->speed * s->dx; s->vy = s->speed * s->dy; s->x += s->vx * DT; s->y += s->vy * DT; s->moving = s->speed > 0.01f;
}

static void face(S *s, S *t) { if (s->u->vehicle) {
        float have = atan2f(s->dy, s->dx), off = adiff(atan2f(t->y - s->y, t->x - s->x), have);
        if (fabsf(off) < 30 * PI / 180) return;
        float r = MIN(fabsf(off) * 180 / PI * s->u->turnprop + s->u->turnflat, s->u->turnmax) * PI / 180 * DT; off = MAX(-r, MIN(r, off)); s->dx = cosf(have + off); s->dy = sinf(have + off);
    } else { float d = hypotf(t->x - s->x, t->y - s->y) + 1e-4f; s->dx = (t->x - s->x) / d; s->dy = (t->y - s->y) / d; } }

static void behave(F *f, int a) {
    S *s = &f->s[a]; const U *u = s->u; int b = pick(f, a); s->charging = 0;
    if (b < 0) {                                                 /* nobody seen: the arena orders it at the nearest enemy */
        float bd = 1e18f; int o = -1;
        for (int v = 0; v < f->n; v++) if (f->s[v].side != s->side && f->s[v].n > 0) { float d = hypotf(f->s[v].x - s->x, f->s[v].y - s->y); if (d < bd) { bd = d; o = v; } }
        if (s->incodi) { s->speed = 0; s->moving = 0; } else if (o >= 0) steer(f, s, f->s[o].x, f->s[o].y, 1, -1); return;
    }
    S *t = &f->s[b]; s->tgt = s->expl = b; float d = hypotf(t->x - s->x, t->y - s->y);
    if (s->incodi) {                                             /* the melee moves its members; the attacker closes in on the other's edge */
        if (s->bind >= 0) { S *e = &f->s[s->bind]; float q = hypotf(e->x - s->x, e->y - s->y), want = MAX(s->R, 1.0f); if (q > want + 0.2f) { float st = MIN(u->combat * DT, q - want); s->x += (e->x - s->x) / q * st; s->y += (e->y - s->y) / q * st; } }
        s->speed = s->vx = s->vy = 0; s->moving = 0; face(s, t); return;
    }
    if (u->style == 1) {
        int bound = s->bind == b;
        if (bound && (!s->moving || d <= s->R + t->R + 1)) { steer(f, s, t->x, t->y, 0, 0); face(s, t); return; }
        if (u->vehicle ? u->chargeadd > 0 && d >= 5 && d <= u->chargemax && s->speed > 0 : d - s->R - t->R <= u->chargerange + u->meleeattack) s->charging = 1;
        steer(f, s, t->x, t->y, 1, -1); return;
    }
    int eng = 0, some = 0; float W = 0, minr = 0; int first = 1;
    for (int i = 0; i < s->nw; i++) {
        Wi *w = &s->w[i]; if (w->w->type == MELEE || (w->own >= 0 && !(s->live >> w->own & 1))) continue;
        W = MAX(W, w->w->rmax); if (!w->w->main) continue;
        if (first) { minr = w->w->rmin; first = 0; }
        if (w->poss == b) eng = 1;
        else if (w->poss >= 0 && d <= w->w->rmax && d >= w->w->rmin && w->w->aim != 1) eng = 1;
        else if (d <= w->w->rmax && d >= w->w->rmin) some = 1;
    }
    float A = MAX(u->range, fabsf(u->rel)), rel = MIN(u->rel, -5), ch = s->dx * t->dx + s->dy * t->dy > -0.5f ? 2.5f : 0;
    int stand = (s->moving && eng && d < A + rel) || (!s->moving && eng && d < W - ch && d < A) || d < minr;
    if (stand) { steer(f, s, t->x, t->y, 0, 0); face(s, t); }
    else if (some && !eng) { steer(f, s, t->x, t->y, 0, 0); s->dx += 0; if (u->vehicle) { float h = atan2f(s->dy, s->dx), o = adiff(atan2f(t->y - s->y, t->x - s->x), h), r = u->turnmax * PI / 180 * DT; o = MAX(-r, MIN(r, o)); s->dx = cosf(h + o); s->dy = sinf(h + o); } else face(s, t); }
    else steer(f, s, t->x, t->y, 1, MAX(0, A + rel - 0.5f));
}

static void bindings(F *f) {
    int B[SQ], n = f->n;
    for (int a = 0; a < n; a++) {
        S *s = &f->s[a]; B[a] = -1; s->nbound = 0; if (s->n < 1 || s->u->style != 1 || s->expl < 0) continue;
        S *t = &f->s[s->expl]; if (t->n < 1) continue;
        int has = 0; for (int i = 0; i < s->nw; i++) if (s->w[i].w->type == MELEE) has = 1;
        if (has && hypotf(t->x - s->x, t->y - s->y) <= reach(s, t)) B[a] = s->expl;
    }
    for (int again = 1, k = 0; again && k < 8; k++) {
        int held[SQ] = {0}, cut[SQ] = {0}; again = 0;
        for (int a = 0; a < n; a++) if (B[a] >= 0) held[B[a]] = 1;
        for (int a = 0; a < n; a++) if (B[a] >= 0 && !held[a] && !f->s[B[a]].u->resist && B[B[a]] >= 0) { cut[B[a]] = 1; }
        for (int a = 0; a < n; a++) if (cut[a]) { B[a] = -1; again = 1; }
    }
    for (int v = 0; v < n; v++) for (;;) {
        int id[SQ], c = 0; float R = MAX(1, f->s[v].R), sum = 0; for (int a = 0; a < n; a++) if (B[a] == v) id[c++] = a;
        if (c < 2) break;
        for (int i = 1; i < c; i++) for (int j = i; j > 0 && f->s[id[j]].R < f->s[id[j - 1]].R; j--) { int q = id[j]; id[j] = id[j - 1]; id[j - 1] = q; }
        for (int i = 0; i < c; i++) { float p = f->s[id[i]].R, q = f->s[id[(i + 1) % c]].R, l = (p + q + R) * R; sum += acosf(MAX(-1, MIN(1, (l - p * q) / (l + p * q)))); }
        if (sum <= 2 * PI + 1e-4f) break;
        int w = id[0]; float wd = -1; for (int i = 0; i < c; i++) { float d = hypotf(f->s[id[i]].x - f->s[v].x, f->s[id[i]].y - f->s[v].y); if (d > wd) { wd = d; w = id[i]; } }
        B[w] = -1;
    }
    for (int a = 0; a < n; a++) { f->s[a].bind = B[a]; if (B[a] >= 0) f->s[B[a]].nbound++; }
    for (int a = 0; a < n; a++) if (B[a] >= 0) {
        S *p[2] = {&f->s[a], &f->s[B[a]]}; float d = hypotf(p[0]->x - p[1]->x, p[0]->y - p[1]->y), q = CL((d - p[0]->R - p[1]->R - 2) / MAX(p[0]->u->melee, p[1]->u->melee));
        for (int k = 0; k < 2; k++) {
            S *s = p[k]; if (s->incodi || !s->u->codi) continue;
            s->incodi = 1; s->codisince = f->t; int i = 0;
            for (int m = 0; m < s->N; m++) if (s->live >> m & 1) { s->active[m] = f->t + (s->u->vehicle ? 0 : (int)(2 * logf(i + 1) * (f->g->stagger + (8 - f->g->stagger) * q) + 0.5f)); i++; }
        }
    }
    for (int a = 0; a < n; a++) { S *s = &f->s[a]; if (s->incodi && s->bind < 0 && !s->nbound && f->t - s->codisince >= 10) s->incodi = 0;
        s->ramp = s->charging || s->incodi ? MIN(1, s->ramp + DT) : MAX(0, s->ramp - DT / 3); }
}

static void spread(F *f) {
    float px[SQ] = {0}, py[SQ] = {0};
    for (int a = 0; a < f->n; a++) for (int b = a + 1; b < f->n; b++) {
        S *s = &f->s[a], *t = &f->s[b]; if (s->n < 1 || t->n < 1 || s->bind == b || t->bind == a) continue;
        float dx = s->x - t->x, dy = s->y - t->y, d = sqrtf(dx * dx + dy * dy), ov = s->R + t->R - d; if (ov <= 1e-4f) continue;
        if (d < 1e-3f) { dx = 0; dy = a & 1 ? 1 : -1; d = 1; }
        float q = 1; if (s->moving || t->moving) { float r = hypotf(s->vx - t->vx, s->vy - t->vy) / (s->speed + t->speed + 1e-4f); q = (1 - MIN(1, r)) * (1 - MIN(1, r)); }
        float ws = s->u->vehicle == t->u->vehicle ? 0.5f : s->u->vehicle ? 0 : 1, wt = 1 - ws; if (s->incodi && !t->incodi) { ws = 0; wt = 1; } else if (t->incodi && !s->incodi) { ws = 1; wt = 0; }
        px[a] += dx / d * ov * q * ws; py[a] += dy / d * ov * q * ws; px[b] -= dx / d * ov * q * wt; py[b] -= dy / d * ov * q * wt;
    }
    for (int a = 0; a < f->n; a++) { S *s = &f->s[a]; float l = hypotf(px[a], py[a]), m = s->u->run * DT; if (l > m) { px[a] *= m / l; py[a] *= m / l; } s->x += px[a]; s->y += py[a]; }
}

static void deaths(F *f) {
    for (int a = 0; a < f->n; a++) {
        S *s = &f->s[a]; if (s->n < 1) continue;
        int pot = 0; for (int i = 0; i < s->N; i++) if (seg(s, i) * s->max >= s->hp - 1e-3f) pot++;
        int die = pot - (s->N - s->n), k = 0; die = MAX(die, __builtin_popcount(s->pend));
        for (; k < die && s->n > 0; k++) {
            int b = -1; float bo = 1e9f;
            for (int m = 0; m < s->N; m++) if (s->live >> m & 1) { float o = s->pend >> m & 1 ? -1 : s->u->order[m] + 0.01f * m; if (o < bo) { bo = o; b = m; } }
            s->live &= ~(1u << b); s->pend &= ~(1u << b); s->n--;
            if (s->u->dex[0] > 0) push(f, a, -1, -1, s->x + s->ox[b], s->y + s->oy[b], s->u->dex, f->t + 2);
            if (s->n > 0) contempt(s, s->max / s->N * s->u->aocloss);
        }
        if (k) { s->pend = 0; if (s->n > 0) layout(f, s); else { s->hp = 0; s->died = f->t; if (s->killer >= 0 && f->s[s->killer].n > 0) contempt(&f->s[s->killer], 200 * f->s[s->killer].u->aockill); } }
        if (s->n > 0 && s->lvl < 10 && s->u->xp[s->lvl] > 0 && s->xp >= s->u->xp[s->lvl]) {
            s->xp -= s->u->xp[s->lvl]; float r = s->hp / s->max; s->max = roundf(s->base * (1 + s->u->lhp[s->lvl])); s->hp = ceilf(s->max * r); s->dmg = 1 + s->u->ldmg[s->lvl]; s->lvl++; contempt(s, s->u->lcharge);
        }
    }
}

/* what squads get back by themselves: Necron squads regrow members, their machines repair, anyone heals away from the fight */
static void mend(F *f) {
    for (int a = 0; a < f->n; a++) {
        S *s = &f->s[a]; const U *u = s->u; if (s->n < 1 || s->hp <= 0) continue;
        if (u->regrow > 0 && f->g->mend > 0) {
            if (s->n >= s->N) s->regrow = 0;
            else if (!s->regrow) s->regrow = f->t + (int)(u->regrow * 16);
            else if (f->t >= s->regrow) {
                int i = s->n, m = 0; float up = s->max * (i >= s->N - 1 ? 1 : seg(s, i + 1)); if (i == s->N - 2) up = s->max * u->first;
                while (s->live >> m & 1) m++;
                s->hp += MAX(0, MIN(up - s->hp, s->max / s->N)); if (s->hp <= seg(s, i) * s->max) s->hp = seg(s, i) * s->max + 1;
                s->live |= 1u << m; s->n++; s->down[m] = 0; s->active[m] = f->t; layout(f, s); s->regrow = s->n < s->N ? f->t + (int)(u->regrow * 16) : 0;
            }
        }
        if (u->repair > 0 && f->g->mend > 0 && f->t % (int)(u->repairt * 16) == 0) s->hp = MIN(s->max, s->hp + (u->repair < 1 ? u->repair * s->max : u->repair) * s->n / s->N);
        if (u->calmheal > 0) {
            int busy = s->incodi; for (int i = 0; i < s->nw && !busy; i++) if (s->w[i].poss >= 0) busy = 1;
            if (busy) s->calm = f->t;
            else if (f->t - s->calm > 160) { float top = s->n >= s->N ? s->max : s->max * (s->n == s->N - 1 ? u->first : seg(s, s->n)); if (s->hp < top) s->hp = MIN(top, s->hp + u->calmheal * DT * s->n / s->N); }
        }
    }
}

/* squads that jump at the enemy and blow up */
static int leap(F *f, int a) {
    S *s = &f->s[a]; const U *u = s->u; if (u->leap <= 0 || s->expl < 0) return 0;
    S *t = &f->s[s->expl]; if (t->n < 1) return 0; float d = hypotf(t->x - s->x, t->y - s->y); if (d - t->R > u->leap) return 0;
    if (f->g->leap > 0) for (int m = 0, k = 0; m < s->N; m++) if (s->live >> m & 1) { int v = candidate(t, s->x, s->y); if (v < 0) break; push(f, a, s->expl, v, t->x + t->ox[v], t->y + t->oy[v], u->dex, f->t + (int)(d / 20 * 16) + 1 + k++ / 3); }
    s->n = 0; s->live = 0; s->hp = 0; s->died = f->t; return 1;
}

static void vision(F *f) {
    for (int a = 0; a < f->n; a++) {
        S *s = &f->s[a]; if (s->u->hidden <= 0 && s->u->conceal <= 0) { s->vis = 3; continue; }
        s->vis = f->t < s->reveal ? 2 : 1;
        for (int b = 0; b < f->n; b++) if (f->s[b].side != s->side && f->s[b].n > 0) { float d = hypotf(f->s[b].x - s->x, f->s[b].y - s->y); if (d <= s->u->conceal) s->vis = 3; else if (d <= s->u->hidden && s->vis < 2) s->vis = 2; }
    }
}

/* areas that strengthen their own side: one kind counts once (the strongest) unless it adds up */
static void auras(F *f) {
    for (int a = 0; a < f->n; a++) f->s[a].admg = f->s[a].ataken = f->s[a].soft = 0;
    for (int b = 0; b < f->n; b++) {
        const S *o = &f->s[b]; const U *u = o->u; if (o->n < 1 || u->aura <= 0) continue;
        for (int a = 0; a < f->n; a++) {
            S *s = &f->s[a]; if (s->n < 1 || hypotf(s->x - o->x, s->y - o->y) > u->aura + (s->side != o->side ? s->R : 0)) continue;
            if (s->side != o->side) { s->soft = MAX(s->soft, u->aurasoft); continue; }
            if (u->aurasum) { s->admg += u->auradmg; s->ataken += u->aurataken; }
            else { s->admg = MAX(s->admg, u->auradmg); s->ataken = MIN(s->ataken, u->aurataken); }
        }
    }
}

static void add(F *f, const U *u, const W *ws, int side, float x, float y) {
    S *s = &f->s[f->n++]; memset(s, 0, sizeof *s); s->u = u; s->side = side; s->x = x; s->y = y; s->dx = side ? -1 : 1; s->N = s->n = (int)u->n; s->live = (1u << s->N) - 1;
    s->base = s->max = s->hp = u->hp; s->pmax = u->pool; s->dmg = 1; s->tgt = s->expl = s->bind = s->killer = -1; s->nw = (int)u->nw;
    for (int i = 0; i < s->nw; i++) { Wi *w = &s->w[i]; w->w = &ws[(int)u->w0 + i]; w->mask = (uint32_t)w->w->mask; w->own = (int)w->w->own; w->cur = w->poss = w->last = w->chosen = -1; w->wasmoving = 1; }
    layout(f, s);
}

static float fight(const U *us, const W *ws, const G *g, const int *k, int na, int nt, float gap, uint32_t seed, float *left, float *when) {
    static _Thread_local F ff; F *f = &ff; f->n = f->ne = 0; f->z = 362436069u ^ (seed * 2654435761u); f->w = 521288629u + seed * 40503u; f->g = g;
    for (int i = 0; i < nt; i++) {
        int side = i >= na, j = side ? i - na : i, c = side ? nt - na : na, row = j / 4, in = MIN(4, c - row * 4);
        add(f, &us[k[i]], ws, side, (side ? 0.5f : -0.5f) * gap + (side ? 8.f : -8.f) * row, (j % 4 - (in - 1) * 0.5f) * 8 + rnd(f) * 0.4f - 0.2f);
    }
    int T = 151 * 16;
    for (f->t = 1; f->t <= T; f->t++) {
        vision(f); auras(f);
        for (int a = 0; a < f->n; a++) if (f->s[a].n > 0) targets(f, a);
        for (int i = 0; i < f->n; i++) { int a = f->t & 1 ? i : f->n - 1 - i; if (f->s[a].n > 0) attack(f, a); }
        for (int i = 0; i < f->ne;) if (f->e[i].t <= f->t) { Ev e = f->e[i]; f->e[i] = f->e[--f->ne]; explode(f, &e); } else i++;
        for (int a = 0; a < f->n; a++) { S *s = &f->s[a]; if (s->n > 0 && s->u->drain > 0 && f->t % 80 == 0) for (int v = 0; v < f->n; v++) { S *t = &f->s[v]; if (t->side != s->side && t->n > 0 && t->u->mechanical && hypotf(t->x - s->x, t->y - s->y) <= 40) s->hp = MIN(s->max, s->hp + 0.5f * hurt(f, a, v, -1, s->u->drain, 10, 0, 2, 0)); } }
        for (int a = 0; a < f->n; a++) { S *s = &f->s[a]; if (s->n > 0 && s->u->sweep[0] > 0 && s->incodi && f->t >= s->swept) { s->swept = f->t + (int)(s->u->sweepevery * 16); push(f, a, -1, -1, s->x, s->y, s->u->sweep, f->t + 1); } }
        deaths(f); mend(f);
        int l[2] = {0, 0}; for (int a = 0; a < f->n; a++) if (f->s[a].n > 0) l[f->s[a].side]++;
        if (!l[0] || !l[1]) break;
        for (int a = 0; a < f->n; a++) { S *s = &f->s[a]; if (s->expl >= 0 && f->s[s->expl].n < 1) s->expl = -1; if (s->killer >= 0 && f->s[s->killer].n < 1) s->killer = -1; }
        for (int a = 0; a < f->n; a++) if (f->s[a].n > 0 && !leap(f, a)) behave(f, a);
        bindings(f); spread(f);
    }
    for (int i = 0; i < nt; i++) left[i] += f->s[i].n > 0 ? f->s[i].hp / f->s[i].base : 0;
    for (int i = 0; i < nt; i++) when[i] += f->s[i].n > 0 ? f->t / 16.f : f->s[i].died / 16.f;
    return f->t / 16.f - 1;
}

/* all fights, each with several seeds; left: health left per squad as a share of what it began with, mean over the seeds */
void run(const U *us, const W *ws, const G *g, int nf, const int *off, const int *na, const int *k, const float *gap, int seeds, int threads, float *left, float *secs, float *won, float *when) {
#pragma omp parallel for schedule(dynamic, 4) num_threads(threads)
    for (int i = 0; i < nf; i++) {
        int n = off[i + 1] - off[i]; float *l = left + off[i], sum = 0; for (int j = 0; j < n; j++) l[j] = when[off[i] + j] = 0;
        won[i] = 0;
        for (int s = 0; s < seeds; s++) {
            float one[SQ] = {0}, a = 0, b = 0; sum += fight(us, ws, g, k + off[i], na[i], n, gap[i], 1 + s + i * 131, one, when + off[i]);
            for (int j = 0; j < n; j++) { l[j] += one[j] / seeds; if (j < na[i]) a += one[j]; else b += one[j]; }
            won[i] += (a > 0 && b <= 0 ? 1.f : a <= 0 ? 0.f : 0.5f) / seeds;
        }
        secs[i] = sum / seeds; for (int j = 0; j < n; j++) when[off[i] + j] /= seeds;
    }
}
