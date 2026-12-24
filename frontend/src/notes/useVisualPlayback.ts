import { useEffect, useState } from "react";

const motionQuery = "(prefers-reduced-motion: reduce)";

export function useVisualPlayback(initial: number, last: number) {
  const [index, setIndex] = useState(initial);
  const [playing, setPlaying] = useState(false);
  const [resume, setResume] = useState(false);
  const [reduced, setReduced] = useState(() => matchMedia(motionQuery).matches);
  useEffect(() => {
    const query = matchMedia(motionQuery);
    function onChange() {
      setReduced(query.matches);
      if (query.matches) setPlaying(false);
    }
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    if (!playing || reduced) return;
    const timer = window.setTimeout(() => {
      if (index >= last) setPlaying(false);
      else setIndex(index + 1);
    }, 3000);
    return () => window.clearTimeout(timer);
  }, [playing, index, last, reduced]);

  useEffect(() => {
    if (playing && index === last) {
      setPlaying(false);
    }
  }, [playing, index, last]);

  function select(next: number) {
    setPlaying(false);
    setResume(false);
    setIndex(next);
  }

  function togglePlay() {
    if (playing) setPlaying(false);
    else {
      // Restart at the beginning after a manual selection or a completed run.
      // A pause may be resumed where the reader left off.
      if (!resume || index === last) setIndex(0);
      setResume(true);
      setPlaying(true);
    }
  }

  return { index, playing, reduced, select, togglePlay };
}
