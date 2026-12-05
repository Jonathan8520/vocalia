// Proxy Cloudflare Pages : transmet /api/* au Worker « vocalia » par liaison de service.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname.startsWith('/api/')) return env.API.fetch(request);
    return Response.redirect('https://jonathan8520.github.io/vocalia/', 302);
  },
};
