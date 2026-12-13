// Shift times are stored in IST (Asia/Kolkata, fixed UTC+05:30) and shown
// alongside their US Eastern equivalent. Eastern time observes daylight
// saving, so the conversion uses today's date: the label reads EST in winter
// and EDT in summer.

const IST_OFFSET_MINUTES = 330;
const IST_ZONE = 'Asia/Kolkata';
const EASTERN_ZONE = 'America/New_York';

function datePartsIn(timeZone, date) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(date);
  const get = (type) => Number(parts.find((p) => p.type === type).value);
  return { year: get('year'), month: get('month'), day: get('day') };
}

// "18:30" or "18:30:00" -> Date for that IST wall-clock time today, or null.
function istTimeToDate(value) {
  const match = /^(\d{1,2}):(\d{2})/.exec(value || '');
  if (!match) return null;
  const { year, month, day } = datePartsIn(IST_ZONE, new Date());
  const utcMs = Date.UTC(year, month - 1, day, Number(match[1]), Number(match[2])) - IST_OFFSET_MINUTES * 60000;
  return new Date(utcMs);
}

function formatClock(date, timeZone) {
  return new Intl.DateTimeFormat('en-US', {
    timeZone,
    hour: 'numeric',
    minute: '2-digit',
  }).format(date);
}

function easternZoneLabel(date) {
  const part = new Intl.DateTimeFormat('en-US', { timeZone: EASTERN_ZONE, timeZoneName: 'short' })
    .formatToParts(date)
    .find((p) => p.type === 'timeZoneName');
  return part ? part.value : 'ET';
}

// Day offset of the Eastern date relative to the IST date (0 or -1).
function easternDayOffset(date) {
  const ist = datePartsIn(IST_ZONE, date);
  const et = datePartsIn(EASTERN_ZONE, date);
  return Math.round((Date.UTC(et.year, et.month - 1, et.day) - Date.UTC(ist.year, ist.month - 1, ist.day)) / 86400000);
}

export function formatIstTime(value) {
  const date = istTimeToDate(value);
  return date ? formatClock(date, IST_ZONE) : '';
}

// Returns { time: '8:00 AM', zone: 'EST', dayOffset: -1 } or null.
export function istToEastern(value) {
  const date = istTimeToDate(value);
  if (!date) return null;
  return {
    time: formatClock(date, EASTERN_ZONE),
    zone: easternZoneLabel(date),
    dayOffset: easternDayOffset(date),
  };
}

// { ist: '6:30 PM – 3:30 AM IST', eastern: '8:00 AM – 5:00 PM EST' } or null.
export function describeShift(start, end) {
  const startEt = istToEastern(start);
  const endEt = istToEastern(end);
  if (!startEt || !endEt) return null;
  // Only the start needs a note: when the IST shift starts before the Eastern
  // calendar day has caught up, it begins the previous evening in Eastern time.
  const startNote = startEt.dayOffset < 0 ? ' (prev. day)' : '';
  return {
    ist: `${formatIstTime(start)} – ${formatIstTime(end)} IST`,
    eastern: `${startEt.time}${startNote} – ${endEt.time} ${endEt.zone}`,
  };
}

// An ISO instant as "10:42 AM" in IST plus its Eastern equivalent,
// e.g. { ist: '10:42 AM IST', eastern: '12:12 AM EST', date: 'Wed, 9 Dec' }.
export function formatInstant(iso) {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return {
    ist: `${formatClock(date, IST_ZONE)} IST`,
    eastern: `${formatClock(date, EASTERN_ZONE)} ${easternZoneLabel(date)}`,
    date: new Intl.DateTimeFormat('en-GB', {
      timeZone: IST_ZONE, weekday: 'short', day: 'numeric', month: 'short',
    }).format(date),
  };
}

// 95 -> "1h 35m"; 40 -> "40m".
export function formatMinutes(minutes) {
  const total = Math.max(0, Math.round(Number(minutes) || 0));
  const h = Math.floor(total / 60);
  const m = total % 60;
  if (!h) return `${m}m`;
  return m ? `${h}h ${m}m` : `${h}h`;
}

// Days of the week shift tracking applies to; values match Python's weekday() (Monday=0).
export const WEEKDAYS = [
  { value: 0, label: 'Mon' },
  { value: 1, label: 'Tue' },
  { value: 2, label: 'Wed' },
  { value: 3, label: 'Thu' },
  { value: 4, label: 'Fri' },
  { value: 5, label: 'Sat' },
  { value: 6, label: 'Sun' },
];

export const DEFAULT_SHIFT_WEEKDAYS = [0, 1, 2, 3, 4];

// "Mon–Fri", "Mon–Sat", "Mon, Wed, Fri", "Every day" or "No days".
export function describeWeekdays(weekdays) {
  const days = [...new Set(Array.isArray(weekdays) ? weekdays : DEFAULT_SHIFT_WEEKDAYS)].sort((a, b) => a - b);
  if (!days.length) return 'No days';
  if (days.length === 7) return 'Every day';
  const contiguous = days.every((day, i) => i === 0 || day === days[i - 1] + 1);
  if (contiguous && days.length > 2) return `${WEEKDAYS[days[0]].label}–${WEEKDAYS[days[days.length - 1]].label}`;
  return days.map((day) => WEEKDAYS[day].label).join(', ');
}
