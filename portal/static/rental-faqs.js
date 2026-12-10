const addQuestion = document.getElementById('add-rental-faq');
const totalForms = document.getElementById('id_faq-TOTAL_FORMS');
const maxForms = Number(document.getElementById('id_faq-MAX_NUM_FORMS').value);

addQuestion.hidden = Number(totalForms.value) >= maxForms;

addQuestion.addEventListener('click', () => {
  const index = Number(totalForms.value);
  if (index >= maxForms) {
    return;
  }
  const template = document.getElementById('rental-faq-template');
  document
    .getElementById('rental-faqs')
    .insertAdjacentHTML('beforeend', template.innerHTML.replaceAll('__prefix__', index));
  totalForms.value = index + 1;
  document.getElementById(`id_faq-${index}-question`).focus();
  addQuestion.hidden = index + 1 >= maxForms;
});
