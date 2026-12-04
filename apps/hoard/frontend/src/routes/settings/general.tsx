import { createFileRoute } from "@tanstack/react-router";

import { FeaturesSection } from "@/features/settings/FeaturesSection";
import { SdsReviewSection } from "@/features/settings/SdsReviewSection";
import { WarnDaysSection } from "@/features/settings/WarnDaysSection";
import { WordsSection } from "@/features/settings/WordsSection";
import { useFeatures } from "@/lib/features";

/** Settings › General: what Hoard is for, the business's own words, and when
 *  lots and safety data sheets are flagged. */
export const Route = createFileRoute("/settings/general")({ component: GeneralSettings });

function GeneralSettings() {
  const { making, kits } = useFeatures();
  return (
    <div className="grid grid-cols-pair gap-4">
      <FeaturesSection />
      {(making || kits) && <WordsSection />}
      <WarnDaysSection />
      <SdsReviewSection />
    </div>
  );
}
