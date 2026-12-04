import Link from "next/link";

export default function Home() {
  return (
    <main style={{ maxWidth: 720, margin: "80px auto", padding: 24 }}>
      <h1>PackForge</h1>
      <p>Idea → manufacturable packaging → quoted factory order.</p>
      <p><Link href="/projects">Projects, compliance, export and quotes →</Link></p>
      <p><Link href="/brief">Start a brief →</Link></p>
      <p><Link href="/design/demo">Phase-1 3D fold demo →</Link></p>
      <p><Link href="/design/edit">Design workspace (2D/3D editor) →</Link></p>
    </main>
  );
}
