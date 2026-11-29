// Small progressive enhancements. Every page works without this file.
document.addEventListener("submit", (event) => {
  const form = event.target;
  const question = form.dataset.confirm;
  if (question && !window.confirm(question)) event.preventDefault();
});

// Picking a doctor on the booking page loads their open times right away.
document.addEventListener("change", (event) => {
  if (event.target.matches("[data-autosubmit]")) event.target.form.requestSubmit();
});

// "Use my location": fill in rounded coordinates (about 1 km) and search.
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-geolocate]");
  if (!button) return;
  const form = button.form;
  const status = form.querySelector("[data-geo-status]");
  if (!navigator.geolocation) {
    status.textContent = "Your browser can't share its location. Enter a ZIP code instead.";
    return;
  }
  status.textContent = "Finding your location…";
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      form.elements.lat.value = pos.coords.latitude.toFixed(2);
      form.elements.lon.value = pos.coords.longitude.toFixed(2);
      form.elements.location.value = "";
      form.requestSubmit();
    },
    () => { status.textContent = "Couldn't get your location. Enter a ZIP code instead."; },
    { timeout: 10000, maximumAge: 600000 }
  );
});
