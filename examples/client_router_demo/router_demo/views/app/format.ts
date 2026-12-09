// Formatted by hand rather than with toLocaleString(), whose output can differ
// between the server's renderer and the browser and break hydration.
export const formatMeters = (value: number) =>
  String(value).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
