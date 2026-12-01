import { Suspense } from "react";
import { DashboardingSource } from "@/components/qc/OneDashboardView";
import { QcSpaces } from "@/components/qc/QcSpaces";

export default function Page() { return <Suspense><DashboardingSource type="SPACE"><QcSpaces /></DashboardingSource></Suspense>; }
