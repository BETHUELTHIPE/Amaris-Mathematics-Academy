export type LiveClassRequestState = {
  error: string;
  suggestedTimes: string[];
  freeTutors: { id: number; name: string }[];
};

export const initialLiveClassRequestState: LiveClassRequestState = { error: "", suggestedTimes: [], freeTutors: [] };
