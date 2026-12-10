(() => {
  const picker = document.getElementById('notice-template');
  const title = document.getElementById('id_title');
  const message = document.getElementById('id_message');
  const drafts = JSON.parse(document.getElementById('notice-template-data').textContent);

  const generalDraft = {
    title: '',
    message: JSON.parse(document.getElementById('notice-starter-message').textContent),
  };

  function enablePicker(editor) {
    document.getElementById('notice-template-picker').hidden = false;
    picker.addEventListener('change', () => {
      const draft = picker.value === '' ? generalDraft : drafts[picker.value];
      if (!draft) {
        return;
      }
      title.value = draft.title;
      editor.setData(draft.message);
      message.value = editor.getData();
    });
  }

  const editor = window.editors?.[message.id];
  if (editor) {
    enablePicker(editor);
  } else {
    window.ckeditorRegisterCallback?.(message.id, enablePicker);
  }
})();
