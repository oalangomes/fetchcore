const button = document.querySelector("[data-copy]");

if (button && navigator.clipboard?.writeText) {
  const checksum = document.getElementById(button.dataset.copy);
  const status = button.nextElementSibling;

  button.hidden = false;
  button.addEventListener("click", async () => {
    status.textContent = "";

    try {
      await navigator.clipboard.writeText(checksum.textContent);
      status.textContent = button.dataset.success;
    } catch {
      status.textContent = button.dataset.error;
    }
  });
}
