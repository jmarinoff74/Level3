import { Suspense } from "react";

import { SandboxClient } from "./SandboxClient";

export default function Page() {
  return (
    <Suspense>
      <SandboxClient />
    </Suspense>
  );
}
