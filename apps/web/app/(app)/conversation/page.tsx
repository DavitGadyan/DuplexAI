import { WithRail } from "@/components/shell/Shell";
import { Icon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/primitives";
import { AgentCards, Conversation, EventLog, ResultCards, SessionControls, TaskCards } from "@/components/voice/panels";

export const metadata = { title: "Conversation" };

export default function ConversationPage() {
  return (
    <WithRail
      header={<PageHeader title="Conversation" icon={<Icon.chat size={20} />} subtitle="Talk now · research runs in background" />}
      rail={<><SessionControls compact /><AgentCards /><EventLog rows={8} /><TaskCards limit={5} /></>}>
      <Conversation tall />
      <div className="mt-5"><ResultCards /></div>
    </WithRail>
  );
}
