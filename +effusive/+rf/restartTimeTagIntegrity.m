function restartTimeTagIntegrity(logSummary)
% Start counting time-tag verdicts again, as a recording starts or ends.
%
% Parameters
% ----------
% logSummary : logical
%     Write the counts so far to the log first, as a recording ends.
%
% Notes
% -----
% The restart follows a storage re-initialization, which stalls the hardware, so the
% next delay is not counted.
%
% Base workspace variables (read and written): `TimeTagIntegrity`, when it exists.

    arguments
        logSummary (1, 1) logical
    end

    if evalin('base', 'exist(''TimeTagIntegrity'', ''var'')') ~= 1
        return
    end
    TimeTagIntegrity = evalin('base', 'TimeTagIntegrity');
    if logSummary && TimeTagIntegrity.nChecked > 0
        effusive.util.logMessage('%s', effusive.rf.timeTagIntegritySummary(TimeTagIntegrity));
    end
    TimeTagIntegrity = effusive.rf.newTimeTagIntegrity();
    TimeTagIntegrity.ignoreNextDelay = true;
    assignin('base', 'TimeTagIntegrity', TimeTagIntegrity);
end
