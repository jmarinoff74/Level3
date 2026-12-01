import { Suspense } from "react";
import { DashboardingSource } from "@/components/qc/OneDashboardView";
import { QcHome } from "@/components/qc/QcHome";

export default function Page() { return <Suspense><DashboardingSource type="DASHBOARD"><QcHome /></DashboardingSource></Suspense>; }
