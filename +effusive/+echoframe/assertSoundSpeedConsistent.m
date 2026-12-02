function assertSoundSpeedConsistent(Resource, TransmitSpec, ReconSpec)
% Check that VSX, the transmit model and the reconstruction use one speed of sound.
%
% Parameters
% ----------
% Resource : struct
%     VSX resources. `Resource.Parameters.speedOfSound` sets how many samples a
%     depth needs and is the reference.
% TransmitSpec : struct
%     EchoFrame transmit specification, with `c0`.
% ReconSpec : struct
%     EchoFrame reconstruction specification, with `c0`.
%
% Raises
% ------
% effusive:soundSpeedMismatch
%     If either EchoFrame spec disagrees with VSX by more than 0.1 %.
%
% Notes
% -----
% There is one setting, `soundSpeed`, but VSX and the two EchoFrame specs each carry
% a copy because each struct belongs to a different system. A reconstruction that
% assumes another speed than the one that set the transmit delays and the receive
% window would compound the angles inconsistently. The tolerance covers the single
% precision of `ReconSpec.c0`.

    arguments
        Resource (1, 1) struct
        TransmitSpec (1, 1) struct
        ReconSpec (1, 1) struct
    end

    reference = double(Resource.Parameters.speedOfSound);
    copies = {'TransmitSpec.c0', double(TransmitSpec.c0); ...
              'ReconSpec.c0', double(ReconSpec.c0)};
    for iCopy = 1:size(copies, 1)
        if abs(copies{iCopy, 2} - reference) > 1e-3 * reference
            error('effusive:soundSpeedMismatch', ...
                '%s is %g m/s but VSX uses %g m/s.', ...
                copies{iCopy, 1}, copies{iCopy, 2}, reference);
        end
    end
end
