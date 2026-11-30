import { Check } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { SetupQuestionRead, SetupRead } from "@/api/generated/hoard.schemas";
import { DialogBody, DialogFooter } from "@/ui/dialog";
import { cn } from "@/ui/lib/utils";
import { WizardDialog, WizardOption } from "@/ui/wizard-dialog";

/** Each question's answer, by its key. */
export type Answers = Record<string, boolean>;

/** The questions `answers` leave to ask, in order: one that follows another
 *  is asked only once that one is answered yes. */
export function asked(questions: SetupQuestionRead[], answers: Answers): SetupQuestionRead[] {
  return questions.filter((question) => question.after === null || answers[question.after]);
}

/** A question's words: the setup's own, else every setup's for its key. */
export function useQuestionWords(setupKey: string) {
  const { t } = useTranslation("setups");
  return (question: string, part: string) =>
    t([`setups.${setupKey}.questions.${question}.${part}`, `questions.${question}.${part}`]);
}

/**
 * Setting Hoard up for `setup`, one of its questions a step, each answered
 * yes or no from its default; the last step's **Start** sends the answers to
 * `onStart`. A question that follows one answered no is skipped.
 */
export function SetupWizard({
  setup,
  open,
  onOpenChange,
  onStart,
  pending,
}: {
  setup: SetupRead;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onStart: (answers: Answers) => void;
  pending: boolean;
}) {
  const { t } = useTranslation("setups");
  const words = useQuestionWords(setup.key);
  const [answers, setAnswers] = useState<Answers>(() =>
    Object.fromEntries(setup.questions.map((question) => [question.key, question.default]))
  );
  const [at, setAt] = useState(0);
  const steps = asked(setup.questions, answers);
  const question = steps[Math.min(at, steps.length - 1)];
  const last = at >= steps.length - 1;
  const close = (next: boolean) => {
    if (!next) setAt(0);
    onOpenChange(next);
  };
  // Only the questions asked are sent; the rest take their defaults, or no.
  const sent = () =>
    Object.fromEntries(steps.map((each) => [each.key, answers[each.key]])) as Answers;

  return (
    <WizardDialog
      open={open}
      onOpenChange={close}
      title={t("wizard.title", { name: t(`setups.${setup.key}.name`) })}
      description={words(question.key, "title")}
      progress={{ current: at + 1, total: steps.length }}
      onBack={at > 0 ? () => setAt(at - 1) : undefined}
      backLabel={t("wizard.back")}
      backDisabled={pending}
    >
      <DialogBody className="flex flex-col gap-3">
        <p className="text-sm text-muted-foreground">{words(question.key, "hint")}</p>
        <div role="radiogroup" aria-label={words(question.key, "title")} className="grid gap-2">
          {[true, false].map((answer) => {
            const chosen = answers[question.key] === answer;
            return (
              <WizardOption
                key={String(answer)}
                role="radio"
                aria-checked={chosen}
                className={cn(chosen && "border-primary bg-accent")}
                title={t(answer ? "wizard.yes" : "wizard.no")}
                description={words(question.key, answer ? "yes" : "no")}
                onClick={() => setAnswers((now) => ({ ...now, [question.key]: answer }))}
              >
                {chosen && <Check aria-hidden className="size-4 text-primary" />}
              </WizardOption>
            );
          })}
        </div>
      </DialogBody>
      <DialogFooter
        submitLabel={last ? t("picker.start") : t("wizard.next")}
        cancel={t("hoard:common.cancel")}
        pending={pending}
        onSubmit={() => (last ? onStart(sent()) : setAt(at + 1))}
      />
    </WizardDialog>
  );
}
