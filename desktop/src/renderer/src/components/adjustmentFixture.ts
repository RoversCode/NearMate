const id = "cb2f282d-f818-42c6-bcac-415123456789";
const reminder_id = "00000000-0000-4000-8000-000000000123";
function stamp(hours: number, minutes = 0, day = 1) {
  return new Date(2035, 2, day, hours, minutes, 0).toISOString();
}
const reminder = {
  reminder_id,
  content: "项目会",
  state: "scheduled",
  trigger_at: stamp(16, 50),
  created_at: stamp(8),
  updated_at: stamp(8),
  finished_at: null,
  ring_count: 0,
  next_ring_at: null,
  finish_reason: null,
  can_modify: true,
  can_cancel: true,
  can_dismiss: false
} as const;
const adjustment = {
  id,
  reminder_id,
  event_at: stamp(17),
  new_event_at: stamp(18),
  new_trigger_at: stamp(17, 50)
};
export const snapshot = {
  runtime_id: "00000000-0000-4000-8000-0000000000aa",
  revision: 2,
  active: [reminder],
  recent: [],
  adjustment
};
export { adjustment, reminder, id, stamp };
