import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "CareGuide Document Intelligence",
  description: "Upload, extract, validate and review invoices.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="border-b border-slate-200 bg-white">
          <div className="mx-auto flex h-14 max-w-7xl items-center gap-6 px-4 sm:px-6">
            <Link href="/" aria-label="Documents" className="tap flex items-center gap-2 font-semibold text-slate-900">
              <span className="grid h-7 w-7 place-items-center rounded-md bg-brand-600 text-xs font-bold text-white">CG</span>
              <span className="hidden sm:inline">Document Intelligence</span>
            </Link>
            <nav className="flex gap-1 text-sm">
              <Link href="/" className="flex items-center rounded-md px-3 py-1.5 text-slate-600 hover:bg-slate-100 hover:text-slate-900">Documents</Link>
              <Link href="/search" className="flex items-center rounded-md px-3 py-1.5 text-slate-600 hover:bg-slate-100 hover:text-slate-900">Search</Link>
            </nav>
          </div>
        </header>
        <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">{children}</main>
      </body>
    </html>
  );
}
