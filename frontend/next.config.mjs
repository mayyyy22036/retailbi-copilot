/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // Image Docker (séance 7) : NEXT_OUTPUT=standalone produit .next/standalone (serveur Node minimal,
  // sans node_modules complet). Laissé vide en développement et dans la CI : « next start » reste utilisable.
  ...(process.env.NEXT_OUTPUT === "standalone" ? { output: "standalone" } : {}),
};

export default nextConfig;
