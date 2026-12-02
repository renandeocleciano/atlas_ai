import { Suspense } from "react";
import { LoadingBlock } from "@/components/common/states";
import { Workspace } from "@/components/workspace/workspace";

export default function InvestigationPage({ params }: PageProps<"/investigations/[id]">) {
  return (
    <Suspense fallback={<LoadingBlock rows={8} />}>
      {params.then(({ id }) => (
        <Workspace id={decodeURIComponent(id)} />
      ))}
    </Suspense>
  );
}
