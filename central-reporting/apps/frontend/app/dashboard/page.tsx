"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

export default function Page() {
  const router = useRouter();
  useEffect(() => {
    // Next's router adds the deployment basePath. Preserve saved-report links
    // and fragments without mounting the editor twice during the redirect.
    router.replace(`/spaces${window.location.search}${window.location.hash}`);
  }, [router]);

  return (
    <p role="status">Opening Spaces… <Link href="/spaces">Continue to Spaces</Link></p>
  );
}
