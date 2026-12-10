document.addEventListener('DOMContentLoaded', () => {
  const block = document.querySelector('select[data-building-locations]');
  if (!block) {
    return;
  }

  const building = block.form.elements.building;
  const floor = block.form.elements.floor;
  const locations = JSON.parse(block.dataset.buildingLocations);
  const allBlocks = block.dataset.allBlocks === 'yes';

  function options(select, values) {
    const placeholder = select.options[0].text;
    select.replaceChildren(
      new Option(placeholder, ''),
      ...values.map((v) => new Option(v, v)),
    );
  }

  function updateFloors() {
    const available = locations.filter(
      (row) =>
        String(row.building_id) === building.value &&
        (row.block === block.value || (allBlocks && !block.value)),
    );
    options(
      floor,
      [...new Set(available.map((row) => row.floor))].sort((a, b) => a - b),
    );
  }

  building.addEventListener('change', () => {
    const available = locations.filter(
      (row) => String(row.building_id) === building.value && row.block,
    );
    options(block, [...new Set(available.map((row) => row.block))].sort());
    updateFloors();
  });

  block.addEventListener('change', updateFloors);
});
