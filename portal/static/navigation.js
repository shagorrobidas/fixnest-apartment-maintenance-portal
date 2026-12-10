(() => {
  'use strict';

  document.querySelectorAll('[data-print-report]').forEach((button) => {
    button.addEventListener('click', () => {
      window.print();
    });
  });

  const menuToggle = document.querySelector('.menu-toggle');
  const menu = document.getElementById('workspace-menu');
  if (!menuToggle || !menu) {
    return;
  }

  function setMenuOpen(open) {
    menuToggle.setAttribute('aria-expanded', String(open));
  }

  menuToggle.addEventListener('click', () => {
    setMenuOpen(menuToggle.getAttribute('aria-expanded') !== 'true');
  });

  menu.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && menuToggle.getClientRects().length) {
      setMenuOpen(false);
      menuToggle.focus();
    }
  });

  setMenuOpen(false);
  menuToggle.hidden = false;
})();
