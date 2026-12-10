import { Async, PageHeader } from "@/components/common";
import { OffenseDetailView } from "@/components/offenses";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useOffenses } from "@/lib/queries";

export default function Offenses() {
  const { id, canEdit } = useAssessmentCtx();
  const q = useOffenses(id, true);

  return (
    <div>
      <PageHeader
        title="Offense Analysis"
        description="Executive summary, health metrics, threshold utilization and lifecycle analysis."
      />
      <Async q={q} rows={4}>
        {(o) => <OffenseDetailView id={id} o={o} canEdit={canEdit} />}
      </Async>
    </div>
  );
}
