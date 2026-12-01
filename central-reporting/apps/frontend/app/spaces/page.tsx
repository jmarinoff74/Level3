import { Suspense } from "react";

import { SandboxClient } from "../sandbox/SandboxClient";

export default function Page() {
  return (
    <Suspense>
      <SandboxClient />
    </Suspense>
  );
}
