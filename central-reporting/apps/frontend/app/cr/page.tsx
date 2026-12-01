"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

export default function Page() {
  const router = useRouter();
  useEffect(() => {
    router.replace(`/qc${window.location.search}${window.location.hash}`);
  }, [router]);
  return <p role="status">Opening Central Reporting… <Link href="/qc">Continue to Dashboard</Link></p>;
}
