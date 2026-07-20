/** @type {import('next').NextConfig} */
const API = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";

const nextConfig = {
  async rewrites() {
    // Proxy panggilan /api/* ke backend FastAPI agar tak perlu urus CORS di dev.
    return [{ source: "/api/:path*", destination: `${API}/:path*` }];
  },
};

export default nextConfig;
