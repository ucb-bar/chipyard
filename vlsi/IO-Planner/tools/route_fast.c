/*
 * route_fast.c: the inner loops of search.py, in C. Built on first use into
 * out/build/route_fast.so (gcc -O2 -shared -fPIC -ffp-contract=off) and called through
 * ctypes. Each function follows the Python one it's named after step for step, ties
 * included, so both give the same routes. IO_PLANNER_NO_C=1 forces the Python versions.
 *
 * Grid: nodes every p um; owner[j * nx + i] is 0 free, a net id, -1 or BLOCKED nobody;
 * cell[] is 0, or 1 + the IO cell index the node lies over.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>

static const int DX[8] = {1, 1, 0, -1, -1, -1, 0, 1};   /* DIRS, same order */
#define PENALTY (-3)    /* PENALTY: free, but costly to cross (scratch copies only) */
#define BLOCKED_ (-2)   /* BLOCKED: nobody, ever */
static const int DY[8] = {0, 1, 1, 1, 0, -1, -1, -1};

/* ---- a binary min-heap of (f, g, s), ordered like Python tuples ---------------------- */
typedef struct { double f, g; long s; } Item;
typedef struct { Item *a; long n, cap; } Heap;

static int item_lt(const Item *x, const Item *y) {
    if (x->f != y->f) return x->f < y->f;
    if (x->g != y->g) return x->g < y->g;
    return x->s < y->s;
}

static int heap_push(Heap *h, Item it) {
    if (h->n == h->cap) {
        long cap = h->cap ? h->cap * 2 : 4096;
        Item *a = realloc(h->a, cap * sizeof(Item));
        if (!a) return 0;
        h->a = a;
        h->cap = cap;
    }
    long i = h->n++;
    while (i > 0) {
        long up = (i - 1) / 2;
        if (!item_lt(&it, &h->a[up])) break;
        h->a[i] = h->a[up];
        i = up;
    }
    h->a[i] = it;
    return 1;
}

static Item heap_pop(Heap *h) {
    Item top = h->a[0], last = h->a[--h->n];
    long i = 0;
    for (;;) {
        long c = 2 * i + 1;
        if (c >= h->n) break;
        if (c + 1 < h->n && item_lt(&h->a[c + 1], &h->a[c])) c++;
        if (!item_lt(&h->a[c], &last)) break;
        h->a[i] = h->a[c];
        i = c;
    }
    if (h->n) h->a[i] = last;
    return top;
}

/* ---- astar() --------------------------------------------------------------------------
 * The window [wi0..wi1] x [wj0..wj1] as its own grid with a blocked border, written to kind
 * (W * (H + 2) bytes, W = wi1 - wi0 + 3, H = wj1 - wj0 + 1): 0 taken, 1 free, 2 free but over
 * another IO cell, 3 another trace (soft) or PENALTY; plus 4 if next to something taken.
 * goals: (gx, gy) in um and the arrival direction gd. tc: the extra cost of a turn of
 * 0..7 x 45 degrees, negative = not allowed. On success path[] holds the local nodes from
 * start to goal and *goal the index of the goal reached.
 * Returns 0 found, 1 no goal free, 2 start taken, 3 walled in, 4 gave up, 5 no path,
 * 6 path[] too small, 7 out of memory. */
int rf_astar(const int *owner, const int *cell, const int *soft, int nx, int ny, double p,
             int wi0, int wj0, int wi1, int wj1, int net, int home, double sx, double sy,
             int n_goals, const double *gx, const double *gy, const int *gd,
             const int *k_min, const int *k_first, const double *tc,
             double over_cell, double rip_cost, double open_cost, long max_exp,
             unsigned char *kind, int *path, int path_cap, int *path_len, int *goal)
{
    (void)ny;
    const int W = wi1 - wi0 + 3, H = wj1 - wj0 + 1;
    const long N = (long)W * (H + 2);
    memset(kind, 0, N);
    for (int j = wj0; j <= wj1; j++) {
        unsigned char *row = kind + (long)(j - wj0 + 1) * W + 1;
        const int *o = owner + (long)j * nx + wi0, *c = cell + (long)j * nx + wi0;
        const int *ob = soft ? soft + (long)j * nx + wi0 : NULL;
        for (int i = 0; i <= wi1 - wi0; i++) {
            int mine = o[i] == 0 || o[i] == net, over = c[i] && c[i] != home;
            if (o[i] == PENALTY) row[i] = 3;
            else if (!soft) row[i] = mine ? (over ? 2 : 1) : 0;
            else row[i] = mine ? (over ? 2 : 1) : ((o[i] != BLOCKED_ && (ob[i] == 0 || ob[i] == net)) ? 3 : 0);
        }
    }
    /* Bit 4: right next to something taken (the edge of a channel). Open nodes cost open_cost
     * times as much, so a trace hugs one side of a channel and leaves the rest for others. */
    for (long L = W; L < N - W; L++) {
        if (!kind[L]) continue;
        for (int d = 0; d < 8; d++)
            if (!kind[L + (long)DY[d] * W + DX[d]]) { kind[L] |= 4; break; }
    }

    /* local(x, y): Python's round() is round-half-to-even, as is rint() */
    #define LOCAL(x, y, out) do { \
        int li_ = (int)rint((x) / p) - wi0 + 1, lj_ = (int)rint((y) / p) - wj0 + 1; \
        (out) = (li_ > 0 && li_ < W - 1 && lj_ > 0 && lj_ <= H) ? (long)lj_ * W + li_ : -1; \
    } while (0)

    unsigned char *goal_mask = calloc(N, 1);
    if (!goal_mask) return 7;
    long *targets = malloc(sizeof(long) * (n_goals ? n_goals : 1));
    int n_targets = 0;
    for (int k = 0; k < n_goals; k++) {
        long L;
        LOCAL(gx[k], gy[k], L);
        if (L >= 0 && kind[L]) {
            if (!goal_mask[L]) targets[n_targets++] = L;
            goal_mask[L] |= (unsigned char)(1 << gd[k]);
        }
    }
    if (!n_targets) { free(goal_mask); free(targets); return 1; }
    long L0;
    LOCAL(sx, sy, L0);
    if (L0 < 0 || !kind[L0]) { free(goal_mask); free(targets); return 2; }

    /* reachable(): any goal node at all, 8-connected, ignoring the turn rules */
    {
        unsigned char *seen = calloc(N, 1);
        long *stack = malloc(sizeof(long) * N);
        if (!seen || !stack) { free(seen); free(stack); free(goal_mask); free(targets); return 7; }
        long top = 0, found = 0;
        stack[top++] = L0;
        seen[L0] = 1;
        while (top) {
            long L = stack[--top];
            if (goal_mask[L]) { found = 1; break; }
            for (int d = 0; d < 8; d++) {
                long q = L + (long)DY[d] * W + DX[d];
                if (seen[q] || !kind[q]) continue;
                if (DX[d] && DY[d] && !(kind[L + DX[d]] && kind[L + (long)DY[d] * W])) continue;
                seen[q] = 1;
                stack[top++] = q;
            }
        }
        free(seen);
        free(stack);
        if (!found) { free(goal_mask); free(targets); return 3; }
    }

    const double SQ2 = sqrt(2.0), r2 = SQ2 - 1;
    double step[8];
    long off[8];
    for (int d = 0; d < 8; d++) {
        step[d] = p * ((DX[d] && DY[d]) ? SQ2 : 1.0);
        off[d] = (long)DY[d] * W + DX[d];
    }
    const long S = N * 18;                      /* state: (node * 9 + direction) * 2 + turned */
    double *best = malloc(sizeof(double) * S);
    long *parent = malloc(sizeof(long) * S);
    Heap heap = {0};
    if (!best || !parent) { free(best); free(parent); free(goal_mask); free(targets); return 7; }
    for (long i = 0; i < S; i++) best[i] = INFINITY;

    #define H_OF(L, out) do { \
        long jj_ = (L) / W, ii_ = (L) % W; double b_ = INFINITY; \
        for (int t_ = 0; t_ < n_targets; t_++) { \
            long gj_ = targets[t_] / W, gi_ = targets[t_] % W; \
            double dx_ = (double)labs(ii_ - gi_), dy_ = (double)labs(jj_ - gj_); \
            double v_ = dx_ > dy_ ? dx_ + r2 * dy_ : dy_ + r2 * dx_; \
            if (v_ < b_) b_ = v_; \
        } \
        (out) = p * b_; \
    } while (0)

    int status = 5;
    long s0 = (L0 * 9 + 8) * 2;
    best[s0] = 0.0;
    parent[s0] = -1;
    double h0;
    H_OF(L0, h0);
    if (!heap_push(&heap, (Item){h0, 0.0, s0})) status = 7;
    long tick = 0;
    while (status == 5 && heap.n) {
        Item it = heap_pop(&heap);
        long s = it.s;
        double g = it.g;
        if (g > best[s] + 1e-9) continue;
        int turned = (int)(s & 1);
        long L = (s >> 1) / 9;
        int d = (int)((s >> 1) % 9);
        if (turned && d < 8 && (goal_mask[L] >> d & 1)) {
            long n = 0;
            for (long q = s; q >= 0; q = parent[q]) n++;
            if (n > path_cap) { status = 6; break; }
            *path_len = (int)n;
            for (long q = s, k = n - 1; q >= 0; q = parent[q], k--) path[k] = (int)((q >> 1) / 9);
            /* the goal: the last one given for this node and direction (Python's dict) */
            *goal = -1;
            for (int k = 0; k < n_goals; k++) {
                long Lk;
                LOCAL(gx[k], gy[k], Lk);
                if (Lk == L && gd[k] == d) *goal = k;
            }
            status = 0;
            break;
        }
        if (++tick > max_exp) { status = 4; break; }
        for (int nd = 0; nd < 8; nd++) {
            double turn;
            int n, nt;
            if (d == 8) { turn = 0.0; n = k_first[nd]; nt = 0; }
            else {
                turn = tc[((nd - d) % 8 + 8) % 8];
                if (turn < 0) continue;                  /* sharper than 90 degrees, or back */
                if (nd == d) { n = 1; nt = turned; } else { n = k_min[nd]; nt = 1; }
            }
            /* run(): n steps from L in direction nd */
            long q = L;
            double cost = 0.0;
            int ok = 1;
            for (int k = 0; k < n; k++) {
                if (DX[nd] && DY[nd] && !(kind[q + DX[nd]] && kind[q + (long)DY[nd] * W])) { ok = 0; break; }
                q += off[nd];
                int kq = kind[q];
                if (!kq) { ok = 0; break; }
                double f = (kq & 3) == 1 ? 1.0 : (kq & 3) == 2 ? over_cell : rip_cost;
                if (!(kq & 4)) f = f * open_cost;
                cost += step[nd] * f;
            }
            if (!ok) continue;
            double ng = g + cost + turn;
            long ns = ((q * 9 + nd) << 1) | nt;
            if (ng < best[ns] - 1e-9) {
                best[ns] = ng;
                parent[ns] = s;
                double hq;
                H_OF(q, hq);
                if (!heap_push(&heap, (Item){ng + hq, ng, ns})) { status = 7; break; }
            }
        }
    }
    free(heap.a);
    free(best);
    free(parent);
    free(goal_mask);
    free(targets);
    return status;
    #undef LOCAL
    #undef H_OF
}

/* ---- grid_distances() -----------------------------------------------------------------
 * Dijkstra over 8 directions from node s0 through nodes owned by nobody or net, with the
 * same corner rule for diagonals; out[name] = the distance to the first of that target's
 * nodes reached (INFINITY if none). t_node[k] / t_name[k]: the target nodes and whose they
 * are. Stops once every name is reached. Returns 0, or 7 out of memory. */
int rf_dist(const int *owner, int nx, int ny, double p, int net, long s0,
            int n_t, const long *t_node, const int *t_name, int n_names, double *out)
{
    const long N = (long)nx * ny;
    double *best = malloc(sizeof(double) * N);
    int *first = malloc(sizeof(int) * N);       /* first target index at a node, -1 none */
    int *next = malloc(sizeof(int) * (n_t ? n_t : 1));
    Heap heap = {0};
    if (!best || !first || !next) { free(best); free(first); free(next); return 7; }
    for (long k = 0; k < N; k++) { best[k] = INFINITY; first[k] = -1; }
    for (int k = n_t - 1; k >= 0; k--) { next[k] = first[t_node[k]]; first[t_node[k]] = k; }
    for (int k = 0; k < n_names; k++) out[k] = INFINITY;
    int left = n_names;
    const double SQ2 = sqrt(2.0);
    best[s0] = 0.0;
    int status = heap_push(&heap, (Item){0.0, 0.0, s0}) ? 0 : 7;
    while (!status && heap.n && left) {
        Item it = heap_pop(&heap);
        long k = it.s;
        double d = it.f;
        if (d > best[k]) continue;
        for (int t = first[k]; t >= 0; t = next[t])
            if (out[t_name[t]] == INFINITY) { out[t_name[t]] = d; left--; }
        long j = k / nx, i = k % nx;
        for (int dd = 0; dd < 8; dd++) {
            long ni = i + DX[dd], nj = j + DY[dd];
            if (ni < 0 || ni >= nx || nj < 0 || nj >= ny) continue;
            long q = nj * nx + ni;
            int fq = owner[q] == 0 || owner[q] == net;
            if (!fq) continue;
            if (DX[dd] && DY[dd]) {
                long a = j * nx + ni, b = nj * nx + i;
                if (!((owner[a] == 0 || owner[a] == net) && (owner[b] == 0 || owner[b] == net))) continue;
            }
            double nd = d + p * ((DX[dd] && DY[dd]) ? SQ2 : 1.0);
            if (nd < best[q]) {
                best[q] = nd;
                if (!heap_push(&heap, (Item){nd, nd, q})) { status = 7; break; }
            }
        }
    }
    free(heap.a);
    free(best);
    free(first);
    free(next);
    return status;
}

/* ---- Grid.claim_segment() -------------------------------------------------------------
 * Every node in [i0..i1] x [j0..j1] closer than dist to the segment a-b: free -> net,
 * someone else's -> -1 (nobody), BLOCKED stays. The distance is computed exactly as
 * _seg_dist of a point does. */
void rf_claim_seg(int *owner, int nx, double p, int i0, int j0, int i1, int j1,
                  double ax, double ay, double bx, double by, double dist, int net, int blocked)
{
    const double vx = bx - ax, vy = by - ay, L = vx * vx + vy * vy;
    for (int j = j0; j <= j1; j++) {
        for (int i = i0; i <= i1; i++) {
            double x = i * p, y = j * p;
            double t = L == 0 ? 0.0 : ((x - ax) * vx + (y - ay) * vy) / L;
            if (t < 0.0) t = 0.0;
            if (t > 1.0) t = 1.0;
            double ex = x - ax - t * vx, ey = y - ay - t * vy;
            if (sqrt(ex * ex + ey * ey) < dist) {
                long k = (long)j * nx + i;
                int cur = owner[k];
                if (cur == 0) owner[k] = net;
                else if (cur != net && cur != blocked) owner[k] = -1;
            }
        }
    }
}

/* ---- Grid.penalize_segment() ------------------------------------------------------------
 * Every free node in [i0..i1] x [j0..j1] closer than dist to the segment a-b becomes PENALTY
 * (free, but costly to cross); everything else is left alone. */
void rf_penalize_seg(int *owner, int nx, double p, int i0, int j0, int i1, int j1,
                     double ax, double ay, double bx, double by, double dist)
{
    const double vx = bx - ax, vy = by - ay, L = vx * vx + vy * vy;
    for (int j = j0; j <= j1; j++) {
        for (int i = i0; i <= i1; i++) {
            long k = (long)j * nx + i;
            if (owner[k] != 0) continue;
            double x = i * p, y = j * p;
            double t = L == 0 ? 0.0 : ((x - ax) * vx + (y - ay) * vy) / L;
            if (t < 0.0) t = 0.0;
            if (t > 1.0) t = 1.0;
            double ex = x - ax - t * vx, ey = y - ay - t * vy;
            if (sqrt(ex * ex + ey * ey) < dist) owner[k] = PENALTY;
        }
    }
}
