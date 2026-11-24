export default function Home() {
  return (
    <main style={{ fontFamily: "system-ui", maxWidth: 640, margin: "48px auto", lineHeight: 1.5 }}>
      <h1>multi-tenant-saas-nextjs</h1>
      <p>
        A multi-tenant SaaS backend on CockroachDB. The API lives under <code>/api</code>: start with{" "}
        <code>POST /api/signup</code>. See the README for every route.
      </p>
    </main>
  );
}
