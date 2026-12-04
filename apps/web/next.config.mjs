/** @type {import('next').NextConfig} */
const nextConfig = {
  webpack: (config) => {
    // Konva's Node entry requires the optional native "canvas" package. The 2D
    // editor only renders in the browser, so keep it out of the bundle.
    config.externals = [...(config.externals ?? []), { canvas: "canvas" }];
    return config;
  },
  // The browser talks to the API through /api so no CORS setup is needed.
  async rewrites() {
    const api = process.env.API_URL ?? "http://localhost:4000";
    return [{ source: "/api/:path*", destination: api + "/:path*" }];
  },
};

export default nextConfig;
