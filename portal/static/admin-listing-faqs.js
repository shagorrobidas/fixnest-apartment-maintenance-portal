document.addEventListener('DOMContentLoaded', () => {
  for (const editor of document.querySelectorAll('[data-faq-editor]')) {
    const rows = editor.querySelector('[data-faq-rows]');
    const add = editor.querySelector('[data-faq-add]');
    const update = () => {
      add.hidden = rows.children.length >= Number(editor.dataset.limit);
      rows.querySelectorAll('[data-faq-remove]').forEach((button) => {
        button.hidden = false;
      });
    };

    editor.addEventListener('click', (event) => {
      if (event.target === add) {
        rows.append(editor.querySelector('template').content.cloneNode(true));
        rows.lastElementChild.querySelector('input').focus();
      } else if (event.target.matches('[data-faq-remove]')) {
        event.target.closest('fieldset').remove();
        add.focus();
      }
      update();
    });

    update();
  }
});
