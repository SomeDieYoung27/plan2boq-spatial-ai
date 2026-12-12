import { useCallback, useState } from 'react';
import Nav from './components/Nav';
import Hero from './components/Hero';
import { CostlyGap, Modes } from './components/Platform';
import VerificationInspector from './components/VerificationInspector';
import Architecture from './components/Architecture';
import Industries from './components/Industries';
import PilotCTA from './components/PilotCTA';
import PilotModal from './components/PilotModal';
import Footer from './components/Footer';

export default function App() {
  const [modal, setModal] = useState<{ open: boolean; preset?: 'synthetic' }>({ open: false });
  const [tab, setTab] = useState(1); // open on the metrology proof (Mode C)

  const openPilot = useCallback((preset?: 'synthetic') => setModal({ open: true, preset }), []);
  const closePilot = useCallback(() => setModal((m) => ({ ...m, open: false })), []);
  const openMode = useCallback((i: number) => {
    setTab(i);
    document.getElementById('demo')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, []);

  return (
    <div className="bg-drafting min-h-screen">
      <a
        href="#demo"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:bg-ink focus:text-obsidian focus:px-3 focus:py-2 focus:text-sm"
      >
        Skip to interactive demo
      </a>
      <Nav onPilot={() => openPilot()} />
      <main>
        <Hero onPilot={() => openPilot()} />
        <CostlyGap />
        <Modes onOpen={openMode} />
        <VerificationInspector tab={tab} onTab={setTab} />
        <Architecture />
        <Industries />
        <PilotCTA onPilot={openPilot} />
      </main>
      <Footer />
      <PilotModal open={modal.open} preset={modal.preset} onClose={closePilot} />
    </div>
  );
}
