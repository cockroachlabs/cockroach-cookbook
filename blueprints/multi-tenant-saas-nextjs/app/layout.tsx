export const metadata = { title: "multi-tenant-saas-nextjs", description: "A multi-tenant SaaS backend on CockroachDB" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
