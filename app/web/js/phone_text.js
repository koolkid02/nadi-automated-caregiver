// Every word on the simulated phone, in English and Hindi only. The Demo controls panel is the operator's and is English.

const WORDS = {
  calling: { en: "Nadi is calling", hi: "Nadi फ़ोन कर रही है" },
  assistant: { en: "Automated assistant", hi: "स्वचालित सहायक" },
  accept: { en: "Accept", hi: "उठाएं" },
  decline: { en: "Decline", hi: "काटें" },
  missedTitle: { en: "Missed call from Nadi", hi: "Nadi की छूटी हुई कॉल" },
  callBack: { en: "Call back", hi: "वापस कॉल करें" },
  reminder: { en: "Medicine reminder", hi: "दवा की याद" },
  callFrom: { en: "Call from Nadi", hi: "Nadi की कॉल" },
  noNotes: { en: "No notifications", hi: "कोई सूचना नहीं" },
  simulated: { en: "Simulated phone", hi: "नकली फ़ोन (सिमुलेशन)" },
  simulatedCall: { en: "Simulated call", hi: "सिमुलेशन कॉल" },
  enableSound: { en: "Tap to enable sound", hi: "आवाज़ चालू करने के लिए दबाएं" },
  mute: { en: "Mute", hi: "म्यूट" },
  speaker: { en: "Speaker", hi: "स्पीकर" },
  keypad: { en: "Keypad", hi: "कीपैड" },
  hideKeypad: { en: "Hide keypad", hi: "कीपैड बंद करें" },
  keypadNote: { en: "The keypad does nothing in this demo.", hi: "इस डेमो में कीपैड का कोई काम नहीं है।" },
  speaking: { en: "Nadi is speaking", hi: "Nadi बोल रही है" },
  listening: { en: "Listening, speak now", hi: "सुन रही है, अब बोलिए" },
  thinking: { en: "Thinking...", hi: "सोच रही है..." },
  muted: { en: "Microphone muted", hi: "माइक्रोफ़ोन म्यूट है" },
  micAllow: { en: "Allow the microphone so Nadi can hear you", hi: "Nadi आपको सुन सके, इसके लिए माइक्रोफ़ोन की अनुमति दें" },
  micRetry: { en: "Retry", hi: "फिर कोशिश करें" },
  noMic: { en: "Voice needs localhost or HTTPS, and a microphone.", hi: "आवाज़ के लिए localhost या HTTPS और माइक्रोफ़ोन चाहिए।" },
  noStt: { en: "Demo mode: speech is not understood here. Use Demo replies beside the phone.", hi: "डेमो मोड: यहाँ बोली समझी नहीं जाती। फ़ोन के पास 'Demo replies' इस्तेमाल करें।" },
  consentOk: { en: "OK, call me", hi: "ठीक है, मुझे कॉल करें" },
  consentNote: { en: "Tap to agree to Nadi's daily medicine calls.", hi: "Nadi की रोज़ की दवा-कॉल के लिए सहमति देने को दबाएं।" },
  endCall: { en: "End call", hi: "कॉल खत्म करें" },
  callEnded: { en: "Call ended", hi: "कॉल पूरी हुई" },
  done: { en: "Done", hi: "ठीक है" },
  youSaid: { en: "You said: ", hi: "आपने कहा: " },
  nadiSaid: { en: "Nadi", hi: "Nadi" },
  couldNot: { en: "Could not send that. Showing where the call is.", hi: "यह नहीं भेजा जा सका। कॉल की स्थिति दिखा रहे हैं।" },
  callNadi: { en: "Call Nadi", hi: "Nadi को कॉल करें" },
  callNadiSub: { en: "Simulated call", hi: "सिमुलेशन कॉल" },
  dialing: { en: "Calling Nadi...", hi: "Nadi को कॉल हो रही है..." },
  answered: { en: "Answered on another screen", hi: "दूसरी स्क्रीन पर उठा ली गई" },
};

const SUBJECT = {
  dose: {
    en: (names) => (names.length ? "Time for your " + names.join(", ") : "Time for your medicines"),
    hi: (names) => (names.length ? "आपकी " + names.join(", ") + " का समय" : "आपकी दवाइयों का समय"),
  },
  setup: { en: () => "Setting up your medicines", hi: () => "आपकी दवाइयाँ तय करना" },
  test: { en: () => "A test call", hi: () => "एक टेस्ट कॉल" },
  welcome: { en: () => "A welcome call", hi: () => "स्वागत कॉल" },
  inbound: { en: () => "You called Nadi", hi: () => "आपने Nadi को कॉल किया" },
  emergency: { en: () => "An urgent call from Nadi", hi: () => "Nadi की एक ज़रूरी कॉल" },
};

// calls.outcome -> the one line on the Call ended screen and in the notification.
const OUTCOME = {
  taken: { en: "Dose marked taken", hi: "खुराक ली हुई दर्ज की गई" },
  not_yet: { en: "Dose not taken yet. Nadi will call again.", hi: "खुराक अभी नहीं ली। Nadi फिर कॉल करेगी।" },
  not_eaten: { en: "Waiting until you have eaten", hi: "आपके खाने तक इंतज़ार" },
  warning: { en: "A warning sign was reported: your family was alerted", hi: "चेतावनी का लक्षण बताया गया: आपके परिवार को खबर दी गई" },
  stopped: { en: "Calls stopped as you asked", hi: "आपके कहने पर कॉल बंद की गईं" },
  agreed: { en: "Your medicine plan is saved", hi: "आपकी दवाओं की योजना सेव हो गई" },
  not_now: { en: "Nothing was saved", hi: "कुछ सेव नहीं हुआ" },
  refused: { en: "Nothing was saved", hi: "कुछ सेव नहीं हुआ" },
  setup_failed: { en: "Nothing was saved", hi: "कुछ सेव नहीं हुआ" },
  replied: { en: "Reply received", hi: "जवाब मिल गया" },
  declined: { en: "Call declined", hi: "कॉल काट दी गई" },
  no_answer: { en: "Missed call", hi: "छूटी हुई कॉल" },
  abandoned: { en: "Call ended", hi: "कॉल खत्म हुई" },
};

export function pickLang(value) {
  return value === "hi" ? "hi" : "en";
}

export function t(lang, key) {
  const entry = WORDS[key];
  return entry ? entry[pickLang(lang)] || entry.en : key;
}

// "Time for your Metformin" for a dose call; the welcome call is a test call labelled "welcome".
export function subject(lang, call) {
  const kind = call.kind === "test" && call.slot_label === "welcome" ? "welcome" : call.kind;
  const entry = SUBJECT[kind] || SUBJECT.test;
  return entry[pickLang(lang)](call.medicines || []);
}

export function outcomeLine(lang, outcome) {
  const entry = OUTCOME[outcome] || OUTCOME.abandoned;
  return entry[pickLang(lang)];
}
