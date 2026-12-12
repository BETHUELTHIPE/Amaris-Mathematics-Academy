export type ActivityWorkflow = {
  writing_at: string | null;
  submitted_at: string | null;
  submitted_on_time: boolean | null;
  photo_id: string | null;
  completed_at: string | null;
  correction_video_ready: boolean;
};
export type JourneyActivity = {
  status: "open" | "final" | "expired";
  started_at: string;
  marked_at?: string | null;
  corrections_at?: string | null;
  earned_marks: number | null;
  possible_marks: number;
  review?: { status: string };
  workflow?: ActivityWorkflow;
};
export type JourneyStep = {
  title: string;
  message: string;
  state: "done" | "current" | "waiting" | "optional" | "paused";
};

export function classJourney(item: JourneyActivity | null, accessibleVideo: boolean, expired = false): JourneyStep[] {
  const w = item?.workflow;
  const reviewed = Boolean(item?.corrections_at);
  const marked = Boolean(item?.marked_at || item?.status === "final");
  const held = item?.review?.status === "pending" || item?.review?.status === "voided";
  const submitted = Boolean(w?.submitted_at);
  const timedOut = (expired || item?.status === "expired") && !submitted && !marked;
  const perfect = marked && item?.earned_marks === item?.possible_marks;
  const complete = Boolean(w?.completed_at) && !held;
  const onTime = submitted && w?.submitted_on_time === true;
  return [
    { title: "Get your activity",
      state: item ? "done" : "current",
      message: item ? "Your questions are ready." : "Choose a subject, level and topic to start." },
    { title: "Write in your book",
      state: w?.writing_at ? "done" : timedOut ? "paused" : item && !submitted && !marked ? "current" : "waiting",
      message: w?.writing_at ? "You told us you started writing." : timedOut ? "This attempt’s timer ended."
        : submitted || marked ? "Writing start wasn’t recorded." : "Use a black pen and number every answer." },
    { title: "Upload your work",
      state: submitted ? "done" : timedOut ? "paused" : item && !marked ? "current" : "waiting",
      message: onTime ? "Your photo was uploaded successfully and received on time."
        : submitted ? "Your photo is saved privately." : timedOut ? "No submission was accepted in time."
        : marked ? "Upload time wasn’t recorded for this activity." : "Send one clear photo of your written answers." },
    { title: "Get your mark",
      state: held ? "paused" : marked ? "done" : submitted ? "current" : "waiting",
      message: item?.review?.status === "voided" ? "The original mark was withdrawn."
        : held ? "Amaris is reviewing this mark." : marked ? "Your practice mark is ready."
        : submitted ? "Ready to mark. Retry if the marking request was interrupted."
        : "Your mark appears once your answers are read and scored." },
    { title: "Review corrections",
      state: held ? "paused" : reviewed ? "done" : marked ? "current" : "waiting",
      message: held ? "Corrections are unavailable for this mark." : reviewed ? "You opened your feedback."
        : "See the correct answers and the steps to get there." },
    { title: "Watch a correction lesson",
      state: held ? "paused" : w?.correction_video_ready ? "done" : "optional",
      message: held ? "New correction lessons are paused for this mark." : w?.correction_video_ready
        ? "Your narrated lesson is ready in your private library." : perfect ? "No mistakes to turn into a lesson."
        : !accessibleVideo ? "Video is not available right now." : "Optional: request a narrated whiteboard lesson after reviewing mistakes." },
    { title: "Celebrate your work",
      state: held ? "paused" : complete ? "done" : onTime ? "current" : "waiting",
      message: held ? "This mark is not counted in progress." : complete ? "Well done! You submitted on time and opened your feedback."
        : onTime ? "Well done on submitting on time! Open your feedback to finish this activity."
        : "An on-time submission and opened feedback complete this activity." },
  ];
}
