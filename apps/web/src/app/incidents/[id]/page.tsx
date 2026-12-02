import { Suspense } from "react";
import { LoadingBlock } from "@/components/common/states";
import { IncidentView } from "./incident-view";

export default function IncidentPage({ params }: PageProps<"/incidents/[id]">) {
  return (
    <Suspense fallback={<LoadingBlock rows={6} />}>
      {params.then(({ id }) => (
        <IncidentView id={decodeURIComponent(id)} />
      ))}
    </Suspense>
  );
}
