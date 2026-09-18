import { ProjectContents } from "@/components/project-contents";

export default async function ProjectPage({ params }: PageProps<"/projects/[projectId]">) {
  const { projectId } = await params;
  return <ProjectContents projectId={projectId} />;
}
