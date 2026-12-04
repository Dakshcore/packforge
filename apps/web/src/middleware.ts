// Sends signed-out visitors to /sign-in before they reach the API-backed screens.
// Without Clerk keys this does nothing and the screens use the dev identity.
import { clerkMiddleware, createRouteMatcher } from "@clerk/nextjs/server";
import { NextResponse } from "next/server";

const isProtected = createRouteMatcher(["/projects(.*)", "/designs(.*)", "/rfqs(.*)", "/factories(.*)", "/billing(.*)"]);
const withClerk = clerkMiddleware(async (auth, req) => { if (isProtected(req)) await auth.protect(); }, { signInUrl: "/sign-in", signUpUrl: "/sign-up" });

export default process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ? withClerk : () => NextResponse.next();

// /api is proxied to apps/api, which verifies the session token itself.
export const config = { matcher: ["/((?!_next|api|.*\..*).*)"] };
