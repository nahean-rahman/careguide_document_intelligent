/** @type {import('next').NextConfig} */
const proxyTarget = process.env.API_PROXY_TARGET; // e.g. http://127.0.0.1:8000 in the single-container image

const nextConfig = {
  reactStrictMode: true,
  async rewrites() {
    return proxyTarget ? [{ source: "/api/:path*", destination: `${proxyTarget}/api/:path*` }] : [];
  },
};
export default nextConfig;
