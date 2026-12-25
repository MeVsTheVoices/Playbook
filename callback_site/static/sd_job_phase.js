const RUNNING_PHASES = [
  { key: "downloading", pattern: /Downloading image|Download progress:/gi, hint: "Downloading image payload. Internet and patience in tandem." },
  { key: "decompressing", pattern: /Decompressing image/gi, hint: "Decompressing image bits. CPU is earning snacks." },
  { key: "writing", pattern: /Flashing image|copied,\s*\d+(?:\.\d+)?\s*[kMGT]?B\/s/gi, hint: "Writing image to disk. Final sync can look quiet for a moment." },
  { key: "verifying", pattern: /Verifying the entire written image|Verifying cloud-init seed/gi, hint: "Reading the card back to verify every byte. Big cards take a few minutes." },
  { key: "injecting", pattern: /Injecting cloud-init files/gi, hint: "Injecting cloud-init files into the boot partition." },
];

// The phase whose marker appears last in stdout is the one currently running.
function deriveRunningPhase(job) {
  const out = String(job.stdout || "");
  let latest = null;
  let latestAt = -1;
  for (const phase of RUNNING_PHASES) {
    for (const match of out.matchAll(phase.pattern)) {
      if (match.index > latestAt) {
        latest = phase;
        latestAt = match.index;
      }
    }
  }
  return latest || { key: "running", hint: "Flashing in progress. Tiny bytes, big ambitions." };
}
