import { NextResponse, type NextRequest } from "next/server";

/**
 * Next.js 16 renamed Middleware to Proxy. This file is the *UX* gate only.
 *
 * The real credential is the JWT in localStorage, which a proxy cannot read or
 * validate. To avoid a blank client-side flash we set a non-HttpOnly marker
 * cookie (`aegis_session`) at login. Redirect decisions here are therefore
 * cosmetic: every API call is still authorised by the FastAPI backend.
 *
 * Hardening path (needs a backend change, deliberately not done here): issue the
 * access token as an HttpOnly, SameSite cookie and verify it in this proxy.
 */
const AUTH_MARKER_COOKIE = "aegis_session";
const PUBLIC_PATH = "/login";

export function proxy(request: NextRequest) {
  // Demo mode deliberately has no credentials; never trap the demo behind login.
  if (process.env.NEXT_PUBLIC_DEMO_MODE === "true") {
    return NextResponse.next();
  }

  const { pathname, search } = request.nextUrl;
  const hasMarker = request.cookies.has(AUTH_MARKER_COOKIE);

  if (pathname === PUBLIC_PATH) {
    if (hasMarker) {
      return NextResponse.redirect(new URL("/dashboard", request.url));
    }
    return NextResponse.next();
  }

  if (!hasMarker) {
    const loginUrl = new URL(PUBLIC_PATH, request.url);
    if (pathname !== "/") {
      loginUrl.searchParams.set("next", `${pathname}${search}`);
    }
    return NextResponse.redirect(loginUrl);
  }

  return NextResponse.next();
}

export const config = {
  matcher: [
    /*
     * Match everything except Next internals, the API proxy and static files.
     * `_next/data` is intentionally not excluded (Next still runs the proxy for
     * it), matching the documented behaviour.
     */
    "/((?!_next/static|_next/image|favicon.ico|robots.txt|sitemap.xml|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico|woff2?)$).*)",
  ],
};
