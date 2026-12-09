import Link from "next/link";
import { Compass } from "lucide-react";

export default function NotFound() {
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <div className="w-full max-w-md rounded-xl border border-border/70 bg-card/60 p-8 text-center">
        <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-muted/60 text-muted-foreground">
          <Compass className="h-6 w-6" aria-hidden="true" />
        </div>
        <h1 className="text-base font-semibold text-foreground">Route not found</h1>
        <p className="mt-1 text-xs text-muted-foreground">
          This AEGIS console route does not exist. Nothing was inferred or substituted.
        </p>
        <Link
          href="/dashboard"
          className="mt-5 inline-flex h-9 items-center justify-center rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90"
        >
          Back to overview
        </Link>
      </div>
    </div>
  );
}
