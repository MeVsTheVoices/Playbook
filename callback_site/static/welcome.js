const kubernetesChoice = document.querySelector('input[name="kubernetes"]');
const netboxChoice = document.querySelector('input[name="netbox"]');
const netboxOperatorChoice = document.querySelector('input[name="netbox_operator"]');

function updateNetBoxOperatorChoice() {
  const canEnable = kubernetesChoice.checked && netboxChoice.checked && !netboxChoice.disabled;
  if (!canEnable) netboxOperatorChoice.checked = false;
  netboxOperatorChoice.disabled = !canEnable;
}

kubernetesChoice.addEventListener("change", updateNetBoxOperatorChoice);
netboxChoice.addEventListener("change", updateNetBoxOperatorChoice);
updateNetBoxOperatorChoice();
