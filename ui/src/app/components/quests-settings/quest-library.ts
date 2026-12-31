import type { QuestActor, QuestCatalog, QuestDefinition } from "../../services/quests.service";

export interface QuestLibrarySection {
    key: QuestDefinition | "unassigned";
    label: string;
    quests: QuestDefinition[];
    actors: QuestActor[];
    leadQuest?: QuestDefinition;
}

interface QuestLinks {
    quest: QuestDefinition;
    previous: Set<QuestLinks>;
    next: Set<QuestLinks>;
    actorIds: Set<string>;
}

export function groupQuestLibrary(catalog: QuestCatalog | null): QuestLibrarySection[] {
    if (!catalog) return [];

    const actors = catalog.actors ?? [];
    const links: QuestLinks[] = catalog.quests.map(quest => ({
        quest, previous: new Set(), next: new Set(), actorIds: new Set(),
    }));
    const linksById = new Map(links.map(link => [link.quest.id, link]));
    const assignedActors = new Set<string>();

    for (const link of links) {
        for (const stage of [...link.quest.stages, link.quest.fallback_stage]) {
            for (const step of stage?.plan ?? []) {
                for (const action of step.actions ?? []) {
                    if (action.actor_id) {
                        link.actorIds.add(action.actor_id);
                        assignedActors.add(action.actor_id);
                    }
                    // The quest runtime defaults set_active to true when active is omitted.
                    if (action.action === "set_active" && action.active !== false && action.quest_id) {
                        const target = linksById.get(action.quest_id);
                        if (target && target !== link) {
                            link.next.add(target);
                            target.previous.add(link);
                        }
                    }
                }
            }
        }
    }

    const actorsFor = (members: QuestLinks[]) => {
        const ids = new Set(members.flatMap(member => [...member.actorIds]));
        return actors.filter(actor => ids.has(actor.id));
    };
    const sections: QuestLibrarySection[] = [];
    const visited = new Set<QuestLinks>();

    for (const link of links) {
        if (visited.has(link)) continue;

        // Walk both ways so branches and quests that converge belong to one section.
        const members = [link];
        visited.add(link);
        for (let i = 0; i < members.length; i++) {
            for (const neighbor of [...members[i].previous, ...members[i].next]) {
                if (!visited.has(neighbor)) {
                    visited.add(neighbor);
                    members.push(neighbor);
                }
            }
        }

        // Show prerequisites first where possible, then include any cyclic remainder.
        const incoming = new Map(members.map(member => [member, member.previous.size]));
        const ordered = members.filter(member => !member.previous.size);
        for (let i = 0; i < ordered.length; i++) {
            for (const next of ordered[i].next) {
                const remaining = incoming.get(next)! - 1;
                incoming.set(next, remaining);
                if (!remaining) ordered.push(next);
            }
        }
        ordered.push(...members.filter(member => incoming.get(member)));
        sections.push({
            key: ordered[0].quest,
            label: "Quest chain",
            leadQuest: ordered[0].quest,
            quests: ordered.map(member => member.quest),
            actors: actorsFor(members),
        });
    }

    const unassignedActors = actors.filter(actor => !assignedActors.has(actor.id));
    if (unassignedActors.length) {
        sections.push({ key: "unassigned", label: "Unassigned actors", quests: [], actors: unassignedActors });
    }
    return sections;
}
