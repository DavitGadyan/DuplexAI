import { Shell } from "@/components/shell/Shell";
import { VoiceRoot } from "@/components/voice/VoiceRoot";

// One voice client for the whole application: the session survives navigation,
// which is what lets the agent move the user between pages while it talks.
export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <VoiceRoot>
      <Shell>{children}</Shell>
    </VoiceRoot>
  );
}
