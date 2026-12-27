/* En testmaskine må ikke nå det, der kun lytter inde i hubben (127.0.0.1), gennem QEMUs indbyggede netværk.
   Hubben stoler på kald fra sig selv. Biblioteket lægges foran connect, sendto, sendmsg og sendmmsg med LD_PRELOAD (app/vm_inside.py). */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <netinet/in.h>
#include <stddef.h>
#include <string.h>
#include <sys/socket.h>

static int inside(const struct sockaddr *a, socklen_t n) {
  if (!a || n < (socklen_t)(offsetof(struct sockaddr, sa_family) + sizeof(a->sa_family))) return 0;
  uint32_t ip; uint16_t port;
  if (a->sa_family == AF_INET) {
    if (n < (socklen_t)sizeof(struct sockaddr_in)) return 0;
    const struct sockaddr_in *v4 = (const void *)a;
    ip = ntohl(v4->sin_addr.s_addr);
    port = ntohs(v4->sin_port);
  } else if (a->sa_family == AF_INET6) {
    if (n < (socklen_t)sizeof(struct sockaddr_in6)) return 0;
    const struct sockaddr_in6 *v6 = (const void *)a;
    port = ntohs(v6->sin6_port);
    if (IN6_IS_ADDR_LOOPBACK(&v6->sin6_addr) || IN6_IS_ADDR_UNSPECIFIED(&v6->sin6_addr)) return 1;
    if (!IN6_IS_ADDR_V4MAPPED(&v6->sin6_addr)) return 0;
    memcpy(&ip, &v6->sin6_addr.s6_addr[12], 4);
    ip = ntohl(ip);
  } else return 0;
  if (ip == 0x7f00000b && port == 53) return 0; /* Dockers egen navneserver */
  return ip >> 24 == 127 || ip >> 24 == 0;
}

#define RESOLVE(sym, var) ({ \
  static __typeof__(var) real_fn = NULL; \
  __typeof__(var) fn = __atomic_load_n(&real_fn, __ATOMIC_ACQUIRE); \
  if (!fn) { \
    fn = (__typeof__(var))dlsym(RTLD_NEXT, sym); \
    if (!fn) { errno = ENOSYS; return -1; } \
    __atomic_store_n(&real_fn, fn, __ATOMIC_RELEASE); \
  } \
  fn; \
})

int connect(int fd, const struct sockaddr *a, socklen_t n) {
  int (*real)(int, const struct sockaddr *, socklen_t) = NULL;
  real = RESOLVE("connect", real);
  if (inside(a, n)) { errno = ECONNREFUSED; return -1; }
  return real(fd, a, n);
}

ssize_t sendto(int fd, const void *b, size_t l, int f, const struct sockaddr *a, socklen_t n) {
  ssize_t (*real)(int, const void *, size_t, int, const struct sockaddr *, socklen_t) = NULL;
  real = RESOLVE("sendto", real);
  if (inside(a, n)) { errno = ECONNREFUSED; return -1; }
  return real(fd, b, l, f, a, n);
}

ssize_t sendmsg(int fd, const struct msghdr *msg, int flags) {
  ssize_t (*real)(int, const struct msghdr *, int) = NULL;
  real = RESOLVE("sendmsg", real);
  if (msg && msg->msg_name && inside((const struct sockaddr *)msg->msg_name, msg->msg_namelen)) { errno = ECONNREFUSED; return -1; }
  return real(fd, msg, flags);
}

#ifdef __linux__
int sendmmsg(int fd, struct mmsghdr *msgvec, unsigned int vlen, int flags) {
  int (*real)(int, struct mmsghdr *, unsigned int, int) = NULL;
  real = RESOLVE("sendmmsg", real);
  if (msgvec) {
    for (unsigned int i = 0; i < vlen; i++) {
      const struct msghdr *msg = &msgvec[i].msg_hdr;
      if (msg->msg_name && inside((const struct sockaddr *)msg->msg_name, msg->msg_namelen)) { errno = ECONNREFUSED; return -1; }
    }
  }
  return real(fd, msgvec, vlen, flags);
}
#endif
