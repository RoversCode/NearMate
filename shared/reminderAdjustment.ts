/** A temporary question on a reminder snapshot. Only the opaque id and the decision go back. */
export type ReminderAdjustment = {
  id: string;
  reminder_id: string;
  event_at: string;
  new_event_at: string;
  new_trigger_at: string;
};

type Scheduled = { reminder_id: string; trigger_at: string; can_modify: boolean };

export function isReminderAdjustment(
  value: unknown,
  active: readonly Scheduled[],
  validId: (s: string) => boolean,
  validDate: (s: unknown) => s is string
): value is ReminderAdjustment {
  if (!value || typeof value !== "object" || Array.isArray(value) || Object.keys(value).length !== 5)
    return false;
  const item = value as Partial<ReminderAdjustment>;
  const alarm = active.find((row) => row.reminder_id === item.reminder_id && row.can_modify);
  if (
    !alarm ||
    typeof item.id !== "string" ||
    !validId(item.id) ||
    !validDate(item.event_at) ||
    !validDate(item.new_event_at) ||
    !validDate(item.new_trigger_at)
  )
    return false;
  const lead = Date.parse(item.event_at) - Date.parse(alarm.trigger_at);
  return (
    lead >= 0 &&
    Date.parse(item.event_at) !== Date.parse(item.new_event_at) &&
    lead === Date.parse(item.new_event_at) - Date.parse(item.new_trigger_at)
  );
}
