/*
 * dsi_listen - native DSI consumer for the MHI2 comm framework (no Java, no vendor SDK).
 *
 * How the stock MMX agents reach a DSI provider (seen on the wire, K3663 emulator, 2026-11-17):
 * they do NOT ask the broker to call them back. They connect straight to the provider agent's
 * own TCP port (21000 + agent id; the RCC's DSIBridge is agent 402 on 10.0.0.16), then
 *   -> INIT          [00][rev 05][agent u16][epoch u16]
 *   <- ANNOUNCE      [01]...
 *   -> SET_FEATURE   [02][01]
 *   -> CREATE_RRSTUB [0c][agent u16][proxy u16][req uuid16][req inst i32]
 *                        [reply uuid16][reply inst i32][reply stub u16]
 *   <- RRSTUB_CREATED[0d][proxy u16][stub u16][..]
 *   <- PROXY_ALIVE   [07][reply stub u16]
 *   -> PROXY_ALIVE   [07][stub u16]
 *   -> CALL          [06][stub u16][method u16][args]          (setNotification ...)
 *   <- CALL          [06][reply stub u16][method u16][args]    (update... replies)
 * Every message is framed as [u32 BE length][payload]. All on ONE TCP connection.
 *
 * This tool only subscribes (setNotification); it calls a setter only when asked
 * explicitly (-c for setCarMenuState). It prints every received message as hex;
 * decode on the host with the DSI schema.
 *
 * Usage:
 *   dsi_listen [-h host] [-p port] [-a agent] [-i instance] [-r] [-c 0|1] [-t secs]
 *              REQ_UUID REPLY_UUID [attr ...]
 *     no attrs     -> setNotification()            (method 4: every attribute)
 *     attrs given  -> setNotification(int[] attrs)  (method 5)
 *     -c 0|1       -> also call method 19 with a bool (DSICarVehicleStates.setCarMenuState)
 *     -m id        -> method id for -c (default 19)
 *     -r           -> re-send the subscription every 30 s
 *     -t secs      -> exit after secs (default: run until the peer closes)
 *     -X id -P hex  -> instead of subscribing, send CALL(id, hex payload) once after attaching
 *                     (repeatable, up to 4 calls, sent in order)
 *     -A id / -L id -> method ids of setNotification() / setNotification(int[]) (default 4 / 5;
 *                     they differ per interface: Navigation 174/175, CarComfort 41/42, CarKombi 33/34)
 *     -S REQ,REP,ALL -> instead of the positional service: subscribe every attribute of several
 *                     services on ONE connection (repeatable, up to 16). Service k (0-based) gets
 *                     proxy k+1 and reply stub 0x1001+k; decode with `decode_dsi.py --stub 0x1001+k`.
 * Defaults: host 10.0.0.16, port 21400 (the car: MIBRoot's port serves the DSI stubs, 21402 refuses), agent 503 (framework "testclient"), instance 0.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <time.h>
#include <unistd.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>

static int g_fd = -1;
static unsigned short g_stub = 0;          /* provider's stub for our proxy */
static const unsigned short REPLY_STUB = 0x1001;
static const unsigned short PROXY_ID = 1;
static unsigned g_m_all = 4, g_m_list = 5;   /* setNotification() / setNotification(int[]) */
#define MAXX 4                                 /* -X/-P: raw calls instead of subscribing */
static int g_nx = 0, g_x_mid[MAXX];
static unsigned char g_x_payload[MAXX][512]; static unsigned g_x_len[MAXX];
#define MAXS 16                                /* -S: several services on one connection */
static int g_ns = 0;
static unsigned char g_sreq[MAXS][16], g_srep[MAXS][16];
static unsigned g_sall[MAXS];
static unsigned short g_sstub[MAXS];

static double now_s(void)
{
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return tv.tv_sec + tv.tv_usec / 1e6;
}
static double g_t0;

static void put16(unsigned char *p, unsigned v) { p[0] = (unsigned char)(v >> 8); p[1] = (unsigned char)v; }
static void put32(unsigned char *p, unsigned long v)
{
    p[0] = (unsigned char)(v >> 24); p[1] = (unsigned char)(v >> 16);
    p[2] = (unsigned char)(v >> 8);  p[3] = (unsigned char)v;
}
static unsigned get16(const unsigned char *p) { return ((unsigned)p[0] << 8) | p[1]; }

static int parse_uuid(const char *s, unsigned char out[16])
{
    int n = 0, hi = -1;
    for (; *s && n < 16; s++) {
        int v;
        if (*s == '-') continue;
        if (*s >= '0' && *s <= '9') v = *s - '0';
        else if (*s >= 'a' && *s <= 'f') v = *s - 'a' + 10;
        else if (*s >= 'A' && *s <= 'F') v = *s - 'A' + 10;
        else return -1;
        if (hi < 0) hi = v; else { out[n++] = (unsigned char)(hi << 4 | v); hi = -1; }
    }
    return n == 16 ? 0 : -1;
}

static void dump(const char *dir, const unsigned char *m, unsigned n)
{
    unsigned i;
    printf("%9.3f %s len=%u ", now_s() - g_t0, dir, n);
    for (i = 0; i < n; i++) printf("%02x", m[i]);
    printf("\n");
    fflush(stdout);
}

static int send_msg(const unsigned char *m, unsigned n)
{
    unsigned char hdr[4];
    put32(hdr, n);
    if (send(g_fd, hdr, 4, 0) != 4) return -1;
    if (send(g_fd, m, n, 0) != (ssize_t)n) return -1;
    dump("TX", m, n);
    return 0;
}

static int read_full(unsigned char *b, unsigned n)
{
    unsigned got = 0;
    while (got < n) {
        ssize_t r = recv(g_fd, b + got, n - got, 0);
        if (r <= 0) {
            if (r < 0 && (errno == EINTR)) continue;
            if (r < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return 0;  /* timeout */
            return -1;
        }
        got += (unsigned)r;
    }
    return 1;
}

/* 1 = message read, 0 = timeout, -1 = closed/error */
static int recv_msg(unsigned char *buf, unsigned cap, unsigned *len)
{
    unsigned char hdr[4];
    unsigned n;
    int r = read_full(hdr, 4);
    if (r <= 0) return r;
    n = ((unsigned)hdr[0] << 24) | ((unsigned)hdr[1] << 16) | ((unsigned)hdr[2] << 8) | hdr[3];
    if (n > cap) { fprintf(stderr, "oversize message %u\n", n); return -1; }
    /* finish the body even if the receive timeout hits in between */
    {
        unsigned got = 0;
        while (got < n) {
            ssize_t k = recv(g_fd, buf + got, n - got, 0);
            if (k <= 0) {
                if (k < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)) continue;
                return -1;
            }
            got += (unsigned)k;
        }
    }
    *len = n;
    return 1;
}

static int subscribe(const int *attrs, int nattrs)
{
    unsigned char m[16 + 4 * 64];
    unsigned n = 0;
    int i;
    m[n++] = 6; put16(m + n, g_stub); n += 2;
    if (nattrs == 0) {
        put16(m + n, g_m_all); n += 2;                   /* setNotification() */
    } else {
        put16(m + n, g_m_list); n += 2;                  /* setNotification(int[]) */
        m[n++] = 0;                                      /* optional: present */
        put32(m + n, (unsigned long)nattrs); n += 4;
        for (i = 0; i < nattrs; i++) { put32(m + n, (unsigned long)attrs[i]); n += 4; }
    }
    return send_msg(m, n);
}

int main(int argc, char **argv)
{
    const char *host = "10.0.0.16";
    int port = 21400, agent = 503, instance = 0, resub = 0, carmenu = -1, method = 19;
    int secs = 0, opt;
    unsigned char req[16], rep[16];
    int attrs[64], nattrs = 0;
    struct sockaddr_in a;
    static unsigned char buf[1 << 20];
    unsigned len;
    double last_sub = 0;

    while ((opt = getopt(argc, argv, "h:p:a:i:rc:m:t:A:L:X:P:S:")) != -1) {
        switch (opt) {
        case 'S': {   /* REQ_UUID,REPLY_UUID,ALL_ID: one more service, setNotification() = ALL_ID */
            char rq[64], rp[64]; unsigned all;
            if (g_ns >= MAXS || sscanf(optarg, "%63[^,],%63[^,],%u", rq, rp, &all) != 3 ||
                parse_uuid(rq, g_sreq[g_ns]) || parse_uuid(rp, g_srep[g_ns])) {
                fprintf(stderr, "bad -S %s (REQ_UUID,REPLY_UUID,ALL_ID; at most %d)\n", optarg, MAXS);
                return 2;
            }
            g_sall[g_ns++] = all;
            break;
        }
        case 'h': host = optarg; break;
        case 'p': port = atoi(optarg); break;
        case 'a': agent = atoi(optarg); break;
        case 'i': instance = atoi(optarg); break;
        case 'r': resub = 1; break;
        case 'c': carmenu = atoi(optarg); break;
        case 'm': method = atoi(optarg); break;
        case 't': secs = atoi(optarg); break;
        case 'A': g_m_all = (unsigned)atoi(optarg); break;
        case 'L': g_m_list = (unsigned)atoi(optarg); break;
        case 'X': if (g_nx < MAXX) { g_x_mid[g_nx] = atoi(optarg); g_x_len[g_nx] = 0; g_nx++; } break;
        case 'P': if (g_nx > 0) {   /* hex payload for the preceding -X */
            const char *h = optarg; unsigned *n = &g_x_len[g_nx - 1];
            while (h[0] && h[1] && *n < sizeof g_x_payload[0]) {
                unsigned v; if (sscanf(h, "%2x", &v) != 1) break;
                g_x_payload[g_nx - 1][(*n)++] = (unsigned char)v; h += 2;
            }
        }
            break;
        default: fprintf(stderr, "bad option\n"); return 2;
        }
    }
    if (g_ns == 0 && (argc - optind < 2 || parse_uuid(argv[optind], req) || parse_uuid(argv[optind + 1], rep))) {
        fprintf(stderr, "usage: dsi_listen [-h host] [-p port] [-a agent] [-i inst] [-r] [-c 0|1] [-m id] [-t secs] REQ_UUID REPLY_UUID [attr...]\n");
        return 2;
    }
    for (opt = optind + 2; opt < argc && nattrs < 64; opt++) attrs[nattrs++] = atoi(argv[opt]);

    setvbuf(stdout, NULL, _IOLBF, 0);
    g_t0 = now_s();
    g_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (g_fd < 0) { perror("socket"); return 1; }
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons((unsigned short)port);
    a.sin_addr.s_addr = inet_addr(host);
    if (connect(g_fd, (struct sockaddr *)&a, sizeof a) != 0) { perror("connect"); return 1; }
    {
        int one = 1;
        struct timeval tv;
        setsockopt(g_fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
        tv.tv_sec = 1; tv.tv_usec = 0;
        setsockopt(g_fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    }
    printf("connected %s:%d as agent %d, instance %d\n", host, port, agent, instance);

    {   /* INIT, protocol revision 5 */
        unsigned char m[6];
        m[0] = 0; m[1] = 5; put16(m + 2, (unsigned)agent); put16(m + 4, 1);
        if (send_msg(m, 6)) { perror("send INIT"); return 1; }
    }

    for (;;) {
        int r = recv_msg(buf, sizeof buf, &len);
        double t = now_s();
        if (secs > 0 && t - g_t0 >= secs) { printf("time limit reached\n"); break; }
        if (r < 0) { printf("peer closed the connection\n"); break; }
        if (r == 0) {
            if (g_stub && resub && t - last_sub >= 30) { subscribe(attrs, nattrs); last_sub = t; }
            continue;
        }
        if (len == 0) continue;
        dump("RX", buf, len);
        switch (buf[0]) {
        case 1: {   /* ANNOUNCE -> SET_FEATURE, then CREATE_RRSTUB */
            unsigned char sf[2] = { 2, 1 };
            unsigned char m[47];
            unsigned n = 0;
            send_msg(sf, 2);
            if (g_ns > 0) {   /* -S: proxy k+1 with reply stub 0x1001+k for every service */
                int k;
                for (k = 0; k < g_ns; k++) {
                    n = 0;
                    m[n++] = 12;
                    put16(m + n, (unsigned)agent); n += 2;
                    put16(m + n, (unsigned)(k + 1)); n += 2;
                    memcpy(m + n, g_sreq[k], 16); n += 16;
                    put32(m + n, (unsigned long)instance); n += 4;
                    memcpy(m + n, g_srep[k], 16); n += 16;
                    put32(m + n, ((unsigned long)(0x8000u | (unsigned)agent) << 16) | (unsigned)(k + 1)); n += 4;
                    put16(m + n, (unsigned)(REPLY_STUB + k)); n += 2;
                    send_msg(m, n);
                }
                break;
            }
            m[n++] = 12;
            put16(m + n, (unsigned)agent); n += 2;
            put16(m + n, PROXY_ID); n += 2;
            memcpy(m + n, req, 16); n += 16;
            put32(m + n, (unsigned long)instance); n += 4;
            memcpy(m + n, rep, 16); n += 16;
            put32(m + n, ((unsigned long)(0x8000u | (unsigned)agent) << 16) | 1u); n += 4;
            put16(m + n, REPLY_STUB); n += 2;
            send_msg(m, n);
            break;
        }
        case 13:    /* RRSTUB_CREATED [proxy][stub]...: attach our proxy at once, then subscribe.
                     * The C++ framework (seen with the native map viewer, agent 322) waits for
                     * this PROXY_ALIVE before it sends its own for our reply stub. */
            if (len >= 5 && g_ns > 0) {
                unsigned k = get16(buf + 1) - 1;
                if (k < (unsigned)g_ns && !g_sstub[k]) {
                    unsigned char pa[3], sn[5];
                    g_sstub[k] = (unsigned short)get16(buf + 3);
                    printf("stub created: proxy %u -> stub %u (reply stub %u)\n", k + 1, g_sstub[k], REPLY_STUB + k);
                    pa[0] = 7; put16(pa + 1, g_sstub[k]);
                    send_msg(pa, 3);
                    sn[0] = 6; put16(sn + 1, g_sstub[k]); put16(sn + 3, g_sall[k]);   /* setNotification() */
                    send_msg(sn, 5);
                }
                break;
            }
            if (len >= 5 && !g_stub) {
                unsigned char pa[3];
                g_stub = (unsigned short)get16(buf + 3);
                printf("stub created: proxy %u -> stub %u\n", get16(buf + 1), g_stub);
                pa[0] = 7; put16(pa + 1, g_stub);
                send_msg(pa, 3);
                if (g_nx > 0) {   /* -X: raw calls (e.g. ASI setConfig, setActive) instead of setNotification */
                    int xi;
                    for (xi = 0; xi < g_nx; xi++) {
                        unsigned char xm[5 + sizeof g_x_payload[0]];
                        xm[0] = 6; put16(xm + 1, g_stub); put16(xm + 3, (unsigned)g_x_mid[xi]);
                        memcpy(xm + 5, g_x_payload[xi], g_x_len[xi]);
                        send_msg(xm, 5 + g_x_len[xi]);
                    }
                } else {
                    subscribe(attrs, nattrs);
                }
                last_sub = now_s();
                if (carmenu >= 0) {
                    unsigned char cm[6];
                    cm[0] = 6; put16(cm + 1, g_stub); put16(cm + 3, (unsigned)method);
                    cm[5] = (unsigned char)(carmenu ? 0xff : 0);   /* eSo serializer: true = 0xff */
                    send_msg(cm, 6);
                }
            }
            break;
        case 7:     /* PROXY_ALIVE for our reply stub: the provider attached it */
            if (len >= 3) printf("provider attached stub %u\n", get16(buf + 1));
            break;
        case 6:     /* CALL to our reply stub: an update/response */
            if (len >= 5)
                printf("UPDATE method %u (%u payload bytes)\n", get16(buf + 3), len - 5);
            break;
        case 11: printf("STUB_FAILED\n"); if (g_ns > 0) break; return 3;
        case 17: printf("REJECT\n"); return 3;
        case 14: {  /* PING: answer in kind */
            unsigned char p[1] = { 14 };
            send_msg(p, 1);
            break;
        }
        default: break;
        }
    }
    close(g_fd);
    return 0;
}
