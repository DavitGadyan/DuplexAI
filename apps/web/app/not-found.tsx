import Link from "next/link";

export default function NotFound() {
  return (
    <main className="grid min-h-dvh place-items-center p-6">
      <div className="card max-w-md p-8 text-center">
        <h1 className="text-3xl font-bold">Not found</h1>
        <p className="mt-3 text-sm text-muted">That page or record does not exist, or it belongs to another organisation.</p>
        <Link href="/" className="btn btn-primary mt-6">Back to the workspace</Link>
      </div>
    </main>
  );
}
