/* Browser voice adapter. The portal can replace this without changing notifications. */
window.SareMaintenanceVoice = {
  speak(language, text, unavailable) {
    if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
      unavailable(); return;
    }
    const prefix = language === 'tamil' ? 'ta' : 'en';
    const voice = window.speechSynthesis.getVoices().find(v => v.lang.toLowerCase().split('-')[0] === prefix);
    if (!voice) { unavailable(); return; }
    try {
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = language === 'tamil' ? 'ta-IN' : 'en-IN';
      utterance.voice = voice;
      utterance.onerror = unavailable;
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(utterance);
    } catch { unavailable(); }
  }
};
