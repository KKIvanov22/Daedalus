import { NewBoardScreen } from "@/components/pcb-editor";

export default async function NewBoardPage({ params }: PageProps<"/projects/[projectId]/boards/new">) { const { projectId } = await params; return <NewBoardScreen projectId={projectId} />; }
