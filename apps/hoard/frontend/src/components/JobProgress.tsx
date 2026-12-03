import { useTranslation } from "react-i18next";

import { type JobRead, JobState } from "@/api/generated/hoard.schemas";
import { numberFormat } from "@/ui/lib/intl";
import { Progress } from "@/ui/progress";

/** How far a job got: waiting to start, trying again after a try that failed,
 *  the step it is at and how much of it is done, done, or why it failed. A
 *  step and a failure are codes, read as `steps.<step>` and `errors.<code>` in
 *  the `jobs` namespace (a failure then among Hoard's common codes). A failure
 *  kept as `CODE: detail` shows the detail, such as what the store said, too. */
export function JobProgress({ job }: { job: JobRead }) {
  const { t, i18n } = useTranslation("jobs");
  const [code, ...rest] = job.error?.split(": ") ?? [];
  const detail = rest.join(": ");
  const details = detail ? (
    <p className="text-xs break-words text-muted-foreground">{t("detail", { detail })}</p>
  ) : null;
  if (job.state === JobState.failed) {
    const keys = code ? [`errors.${code}`, `hoard:errors.${code}`] : [];
    return (
      <div role="alert" className="flex flex-col gap-1">
        <p className="text-sm text-destructive">{t([...keys, "failed"])}</p>
        {details}
      </div>
    );
  }
  if (job.state === JobState.done) {
    return <p className="text-sm text-muted-foreground">{t("done")}</p>;
  }
  // A queued job with an error is waiting to try again.
  const step =
    job.state === JobState.queued
      ? t(job.error ? "retrying" : "queued")
      : t([...(job.step ? [`steps.${job.step}`] : []), "running"]);
  const counted = job.done !== null && job.total !== null && job.total > 0;
  const number = numberFormat(i18n.resolvedLanguage);
  return (
    <div role="status" className="flex min-w-40 flex-col gap-1">
      <span className="text-sm text-muted-foreground">
        {counted
          ? t("count", {
              step,
              done: number.format(job.done ?? 0),
              total: number.format(job.total ?? 0),
            })
          : step}
      </span>
      {counted && <Progress value={job.done} max={job.total ?? undefined} aria-label={step} />}
      {job.state === JobState.queued && details}
    </div>
  );
}
